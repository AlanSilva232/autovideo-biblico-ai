"""Testes sem rede para reutilização/adaptação de vídeos prontos para outro idioma (ex.: Inglês)."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import src.profiles as profiles_mod
import src.video_adapter as adapter_mod
from src.config import AppConfig
from src.models import Scene, VideoScript
from src.pipeline import PipelineResult, load_script_json, load_state, script_to_dict
from src.video_adapter import (
    _parse_translated_script,
    adapt_existing_video,
    ensure_english_profile_from,
    list_adaptable_videos,
)


def _write_jpg(path: Path, color: tuple[int, int, int] = (100, 120, 140)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (180, 320), color=color).save(path, format="JPEG")


def _make_pt_script() -> VideoScript:
    return VideoScript(
        topic="Paulo e Silas na prisão (Atos 16:25-34)",
        title="Milagre à Meia-Noite na Prisão Romana",
        description="História de fé em português.",
        hashtags=["#biblia", "#shorts"],
        visual_style="3d: pixar style",
        bible_reference="Atos 16:25-34",
        character_anchor="40-year-old apostle Paul with dark beard in earth-brown wool cloak",
        scenes=[
            Scene(
                index=i,
                narration=f"Narração em português da cena {i}.",
                image_prompt=f"Paul in Roman dungeon scene {i}",
                stock_query="roman dungeon",
                has_protagonist=(i <= 5),
            )
            for i in range(1, 7)
        ],
    )


class VideoAdapterTest(unittest.TestCase):
    def test_parse_translated_script_preserves_visuals_and_sync(self) -> None:
        src = _make_pt_script()
        cfg = AppConfig.from_env(env_path=Path("/nonexistent/.env"))
        cfg.language = "en-US"
        cfg.show_top_badge = True
        translated_json = {
            "title": "Midnight Miracle in a Roman Prison",
            "bible_reference": "Acts 16:25-34",
            "description": "How praise shattered iron chains at midnight.",
            "hashtags": ["biblestories", "#shorts"],
            "scenes": [
                {"index": i, "narration": f"English narration for scene {i}."}
                for i in range(1, 7)
            ],
        }
        out = _parse_translated_script(src, translated_json, cfg)
        self.assertEqual(out.title, "Midnight Miracle in a Roman Prison")
        self.assertEqual(out.bible_reference, "Acts 16:25-34")
        self.assertEqual(out.character_anchor, src.character_anchor)
        self.assertEqual(out.hashtags, ["#biblestories", "#shorts"])
        self.assertEqual(len(out.scenes), 6)
        for orig, new in zip(src.scenes, out.scenes):
            self.assertEqual(new.image_prompt, orig.image_prompt)
            self.assertEqual(new.stock_query, orig.stock_query)
            self.assertEqual(new.has_protagonist, orig.has_protagonist)
            self.assertIn("English narration", new.narration)

        # Se a tradução devolver quantidade errada de cenas, falha claramente
        bad_json = dict(translated_json, scenes=[{"index": 1, "narration": "Only one"}])
        with self.assertRaises(ValueError):
            _parse_translated_script(src, bad_json, cfg)

    def test_list_and_adapt_existing_video_reuses_visuals_without_image_generation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            tmp_profiles_dir = tmp_root / "profiles"
            tmp_profiles_file = tmp_profiles_dir / "profiles.json"
            tmp_pt_out = tmp_root / "output"

            # Cria 1 vídeo pronto (12 imagens + character_ref.jpg) e 1 incompleto (só 2 imagens)
            ready_dir = tmp_pt_out / "lote_20261220_1900_milagre-prisao"
            ready_dir.mkdir(parents=True)
            pt_script = _make_pt_script()
            (ready_dir / "script.json").write_text(
                json.dumps(script_to_dict(pt_script, "3d"), ensure_ascii=False),
                encoding="utf-8",
            )
            for s in range(1, 7):
                for sh in (1, 2):
                    _write_jpg(ready_dir / "visuals" / f"scene_{s:02d}_shot_{sh:02d}.jpg")
            _write_jpg(ready_dir / "visuals" / "character_ref.jpg")
            (ready_dir / "video_final.mp4").write_bytes(b"fake-mp4")

            incomplete_dir = tmp_pt_out / "lote_incompleto"
            incomplete_dir.mkdir(parents=True)
            (incomplete_dir / "script.json").write_text(
                json.dumps(script_to_dict(pt_script, "3d"), ensure_ascii=False),
                encoding="utf-8",
            )
            _write_jpg(incomplete_dir / "visuals" / "scene_01_shot_01.jpg")

            with (
                mock.patch.object(profiles_mod, "ROOT_DIR", tmp_root),
                mock.patch.object(profiles_mod, "PROFILES_DIR", tmp_profiles_dir),
                mock.patch.object(profiles_mod, "PROFILES_FILE", tmp_profiles_file),
            ):
                en_prof = ensure_english_profile_from("biblico")
                self.assertEqual(en_prof.language, "en-US")
                # Chamada repetida reutiliza o mesmo perfil sem duplicar
                en_prof_again = ensure_english_profile_from("biblico")
                self.assertEqual(en_prof_again.id, en_prof.id)

                cands = list_adaptable_videos("biblico", en_prof.id)
                self.assertEqual(len(cands), 1)
                self.assertEqual(cands[0]["folder"], "lote_20261220_1900_milagre-prisao")
                self.assertEqual(cands[0]["images_count"], 12)
                self.assertFalse(cands[0]["already_adapted"])

                captured_pipeline_kwargs: dict[str, object] = {}

                def fake_run_pipeline(**kwargs):
                    captured_pipeline_kwargs.update(kwargs)
                    pdir: Path = kwargs["project_dir"]
                    mp4 = pdir / "video_final.mp4"
                    mp4.write_bytes(b"english-mp4")
                    srt = pdir / "legendas.srt"
                    srt.write_text("1\n00:00:00,000 --> 00:00:02,000\nHello\n", encoding="utf-8")
                    loaded = load_script_json(pdir / "script.json")
                    assert loaded is not None
                    return PipelineResult(
                        project_dir=pdir,
                        video_path=mp4,
                        srt_path=srt,
                        script_json_path=pdir / "script.json",
                        script=loaded,
                        llm_used="existing",
                        scene_audios=[],
                        scene_assets=[],
                        duration_seconds=70.5,
                        total_words=180,
                    )

                with mock.patch.object(adapter_mod, "run_video_pipeline", side_effect=fake_run_pipeline):
                    res = adapt_existing_video(
                        source_profile_id="biblico",
                        source_folder="lote_20261220_1900_milagre-prisao",
                        target_profile_id=en_prof.id,
                        voice="en-US-ChristopherNeural",
                        offline=True,
                        env_path=Path("/nonexistent/.env"),
                    )

                self.assertEqual(captured_pipeline_kwargs["visual_mode"], "existing-only")
                self.assertEqual(captured_pipeline_kwargs["config"].language, "en-US")
                self.assertEqual(captured_pipeline_kwargs["config"].tts_voice, "en-US-ChristopherNeural")
                # Todas as 12 imagens + character_ref foram copiadas sem gerar novas imagens
                copied_jpgs = list((res.project_dir / "visuals").glob("*.jpg"))
                self.assertEqual(len(copied_jpgs), 13)
                # Metadado adapted_from salvo no state.json
                st = load_state(res.project_dir)
                self.assertEqual(st["adapted_from"]["folder"], "lote_20261220_1900_milagre-prisao")
                # Agora a listagem marca como já adaptado
                cands_after = list_adaptable_videos("biblico", en_prof.id)
                self.assertTrue(cands_after[0]["already_adapted"])


if __name__ == "__main__":
    unittest.main()
