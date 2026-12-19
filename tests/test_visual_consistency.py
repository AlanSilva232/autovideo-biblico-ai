"""Testes sem rede para consistência visual de personagens, limpeza de prompts e Fooocus FaceSwap/IP."""
from __future__ import annotations

import base64
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest import mock

import requests
from PIL import Image

from src.config import AppConfig
from src.models import Scene
from src.script_generator import (
    HOOK_FORMULAS,
    _build_system_prompt,
    _parse_script,
    generate_demo_script,
    sanitize_anchor_placeholder,
)
from src.styles import get_visual_style
from src.visual_generator import (
    CHARACTER_REF_FILENAME,
    _strip_duplicate_style_suffix,
    generate_visuals,
)
from src.visual_shots import expand_scene_to_shots


def _make_fake_jpeg_b64(color: tuple[int, int, int] = (140, 100, 60)) -> str:
    buf = BytesIO()
    Image.new("RGB", (180, 320), color=color).save(buf, format="JPEG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _make_response(status_code: int = 200, json_data: Any = None, text: str = "") -> mock.MagicMock:
    resp = mock.MagicMock()
    resp.status_code = status_code
    resp.text = text
    resp.json.return_value = json_data
    if status_code >= 400:
        err = requests.exceptions.HTTPError(f"HTTP {status_code}", response=resp)
        resp.raise_for_status.side_effect = err
    else:
        resp.raise_for_status.return_value = None
    return resp


class PromptSanitizationAndShotsTest(unittest.TestCase):
    def test_sanitize_removes_literal_from_character_anchor_leak(self) -> None:
        anchor = "17-year-old Hebrew shepherd boy with curly dark brown hair, faded blue linen tunic and leather belt"
        leaked = "Cinematic medium shot of the young shepherd boy from character_anchor kneeling beside a stream"
        cleaned = sanitize_anchor_placeholder(leaked, anchor)
        self.assertNotIn("character_anchor", cleaned.lower())
        self.assertIn("curly dark brown hair", cleaned)
        self.assertIn("faded blue linen tunic", cleaned)

    def test_parse_script_respects_has_protagonist_and_scene6_landscape(self) -> None:
        style = get_visual_style("3d")
        data = {
            "title": "Davi e Golias",
            "bible_reference": "1 Samuel 17:40-50",
            "character_anchor": "17-year-old Hebrew shepherd boy with curly dark brown hair and faded blue linen tunic",
            "scenes": [
                {
                    "narration": "Cena 1 com Davi.",
                    "has_protagonist": True,
                    "image_prompt": "Wide shot of the shepherd boy from character_anchor standing on a dusty ridge",
                    "stock_query": "valley",
                },
                {
                    "narration": "Cena 2 só com o gigante.",
                    "has_protagonist": False,
                    "image_prompt": "Towering silhouette of Goliath in heavy bronze armor across the valley",
                    "stock_query": "giant",
                },
                {"narration": "Cena 3.", "image_prompt": "Selecting river stones", "stock_query": "stream"},
                {"narration": "Cena 4.", "image_prompt": "Swinging leather sling", "stock_query": "sling"},
                {"narration": "Cena 5.", "image_prompt": "Victory in the valley", "stock_query": "valley"},
                {
                    "narration": "Cena 6 paisagem final.",
                    "image_prompt": "Serene ancient valley at golden sunrise with peaceful clouds",
                    "stock_query": "sunrise",
                },
            ],
        }
        script = _parse_script("Davi e Golias", data, style)
        self.assertTrue(script.scenes[0].has_protagonist)
        self.assertFalse(script.scenes[1].has_protagonist)
        self.assertFalse(script.scenes[5].has_protagonist)
        # Cena 1 limpou 'from character_anchor'
        self.assertNotIn("character_anchor", script.scenes[0].image_prompt.lower())
        # Cena 2 (Goliath sozinho) NÃO recebeu o shepherd boy injetado
        self.assertNotIn("faded blue linen tunic", script.scenes[1].image_prompt.lower())
        # Cena 6 (paisagem) NÃO recebeu o shepherd boy injetado
        self.assertNotIn("faded blue linen tunic", script.scenes[5].image_prompt.lower())

    def test_expand_shots_strips_conflicting_framing_and_skips_anchor_for_landscape(self) -> None:
        anchor = "40-year-old bearded apostle Paul in earth-brown wool cloak and cream linen tunic"
        char_scene = Scene(
            index=1,
            narration="Paulo na prisão.",
            image_prompt="Cinematic low-angle shot of Paul praying in a Roman dungeon",
            stock_query="dungeon",
            has_protagonist=True,
        )
        shots = expand_scene_to_shots(char_scene, shots_per_scene=2, character_anchor=anchor)
        self.assertEqual(len(shots), 2)
        self.assertIn("Wide establishing shot", shots[0].image_prompt)
        self.assertIn("medium close-up", shots[1].image_prompt)
        # Não manteve prefixo de câmera conflitante "Cinematic low-angle shot of"
        self.assertNotIn("Cinematic low-angle shot of", shots[1].image_prompt)
        # Âncora aparece logo no início (antes do fim do prompt)
        self.assertIn(anchor, shots[0].image_prompt)
        self.assertLess(shots[0].image_prompt.index(anchor), shots[0].image_prompt.index("Roman dungeon"))

        landscape_scene = Scene(
            index=6,
            narration="Amanhecer.",
            image_prompt="Wide majestic shot of ancient valley at sunrise",
            stock_query="sunrise",
            has_protagonist=False,
        )
        env_shots = expand_scene_to_shots(landscape_scene, shots_per_scene=2, character_anchor=anchor)
        self.assertNotIn(anchor, env_shots[0].image_prompt)
        self.assertNotIn(anchor, env_shots[1].image_prompt)
        self.assertNotIn("facial expression", env_shots[1].image_prompt)

    def test_strip_duplicate_style_suffix_for_fooocus(self) -> None:
        style = get_visual_style("3d")
        full = f"Wide shot of Noah building the ark, {style.prompt_suffix}, vertical 9:16 composition"
        stripped = _strip_duplicate_style_suffix(full, "3d")
        self.assertNotIn("Unreal Engine 5 render quality", stripped)
        self.assertIn("Noah building the ark", stripped)

    def test_opening_hook_formulas_and_prompts_enforce_short_punchy_scroll_stopper(self) -> None:
        self.assertGreaterEqual(len(HOOK_FORMULAS), 6)
        for formula in HOOK_FORMULAS:
            self.assertIn("6 E 11 PALAVRAS", formula["instruction"].upper())
            self.assertIn("6 TO 11 WORDS", formula["instruction_en"].upper())
            self.assertNotIn("O que você faria se", formula["instruction"])
            self.assertNotIn("Tudo parecia", formula["instruction"])

        style = get_visual_style("3d")
        pt_sys = _build_system_prompt(style=style, target_duration=72)
        self.assertIn("REGRA DE OURO DOS PRIMEIROS 3 SEGUNDOS", pt_sys)
        self.assertIn("O que você faria se", pt_sys)  # listado nas proibições

        demo = generate_demo_script("Benaia", style_key="3d")
        first_sentence = demo.scenes[0].narration.split(".")[0].strip()
        self.assertLessEqual(len(first_sentence.split()), 13)
        self.assertNotIn("A neve caía", first_sentence)


class FooocusCharacterConsistencyTest(unittest.TestCase):
    def _make_fooocus_config(self, out_dir: Path) -> AppConfig:
        cfg = AppConfig.from_env(env_path=Path("/nonexistent/.env"))
        cfg.output_dir = out_dir
        cfg.visual_style = "3d"
        cfg.visual_shots_per_scene = 2
        cfg.visual_provider = "fooocus"
        cfg.visual_provider_order = ["fooocus"]
        cfg.fooocus_api_url = "https://mock-fooocus.example"
        cfg.character_consistency = True
        cfg.fooocus_character_mode = "faceswap_ip"
        return cfg

    def test_fooocus_creates_char_ref_and_uses_faceswap_plus_ip_and_scene_ip(self) -> None:
        fake_b64 = _make_fake_jpeg_b64()
        calls: list[tuple[str, dict[str, Any]]] = []

        def fake_post(url: str, headers: dict[str, str], json: dict[str, Any], timeout: int) -> mock.MagicMock:
            calls.append((url, json))
            return _make_response(200, [{"base64": fake_b64}])

        scenes = [
            Scene(index=1, narration="Cena 1", image_prompt="David facing the valley", stock_query="valley", has_protagonist=True),
            Scene(index=2, narration="Cena 2", image_prompt="Sunrise over empty hills", stock_query="sunrise", has_protagonist=False),
        ]
        anchor = "17-year-old Hebrew shepherd boy with curly dark brown hair and faded blue linen tunic"

        with tempfile.TemporaryDirectory() as tmp:
            work_dir = Path(tmp) / "video"
            cfg = self._make_fooocus_config(Path(tmp))
            with mock.patch("src.visual_generator.requests.post", side_effect=fake_post):
                assets = generate_visuals(scenes, work_dir, cfg, character_anchor=anchor)

            self.assertEqual(len(assets), 4)
            # Retrato referência foi criado mas NÃO entra na lista de shots do vídeo
            self.assertTrue((work_dir / "visuals" / CHARACTER_REF_FILENAME).is_file())
            self.assertEqual(len(calls), 5)  # 1 char_ref + 4 shots

            # Call 0: character_ref via v1 text-to-image
            self.assertTrue(calls[0][0].endswith("/v1/generation/text-to-image"))
            self.assertIn("character reference portrait", calls[0][1]["prompt"].lower())

            # Call 1: Scene 1 Shot 1 -> v2 text-to-image-with-ip com FaceSwap + ImagePrompt (CharIP)
            self.assertTrue(calls[1][0].endswith("/v2/generation/text-to-image-with-ip"))
            types_s1_1 = [p["cn_type"] for p in calls[1][1]["image_prompts"]]
            self.assertEqual(types_s1_1, ["FaceSwap", "ImagePrompt"])
            self.assertIn("FaceSwap+CharIP", assets[0].provider)

            # Call 2: Scene 1 Shot 2 -> v2 com FaceSwap + ImagePrompt (SceneIP do Shot 1)
            self.assertTrue(calls[2][0].endswith("/v2/generation/text-to-image-with-ip"))
            types_s1_2 = [p["cn_type"] for p in calls[2][1]["image_prompts"]]
            self.assertEqual(types_s1_2, ["FaceSwap", "ImagePrompt"])
            self.assertIn("FaceSwap+SceneIP", assets[1].provider)

            # Call 3: Scene 2 (has_protagonist=False) Shot 1 -> v1 sem FaceSwap!
            self.assertTrue(calls[3][0].endswith("/v1/generation/text-to-image"))
            self.assertNotIn("image_prompts", calls[3][1])

            # Call 4: Scene 2 (has_protagonist=False) Shot 2 -> v2 só com ImagePrompt (SceneIP), sem FaceSwap!
            self.assertTrue(calls[4][0].endswith("/v2/generation/text-to-image-with-ip"))
            types_s2_2 = [p["cn_type"] for p in calls[4][1]["image_prompts"]]
            self.assertEqual(types_s2_2, ["ImagePrompt"])
            self.assertIn("SceneIP", assets[3].provider)

    def test_fooocus_faceswap_http_500_falls_back_gracefully_to_ip_only(self) -> None:
        fake_b64 = _make_fake_jpeg_b64()
        calls: list[tuple[str, dict[str, Any]]] = []

        def fake_post(url: str, headers: dict[str, str], json: dict[str, Any], timeout: int) -> mock.MagicMock:
            calls.append((url, json))
            ips = json.get("image_prompts") or []
            if any(p.get("cn_type") == "FaceSwap" for p in ips):
                return _make_response(500, text="InsightFace no face detected")
            return _make_response(200, [{"base64": fake_b64}])

        scenes = [
            Scene(index=1, narration="Cena 1", image_prompt="Stylized hero in desert", stock_query="desert", has_protagonist=True),
        ]
        anchor = "Stylized 3D young hero wearing red scarf and brown cloak"

        with tempfile.TemporaryDirectory() as tmp:
            work_dir = Path(tmp) / "video"
            cfg = self._make_fooocus_config(Path(tmp))
            with mock.patch("src.visual_generator.requests.post", side_effect=fake_post):
                assets = generate_visuals(scenes, work_dir, cfg, character_anchor=anchor)

            self.assertEqual(len(assets), 2)
            # Shot 1 tentou FaceSwap (500) e caiu para CharIP; Shot 2 nem perdeu tempo tentando FaceSwap de novo!
            faceswap_attempts = [
                c for c in calls if any(p.get("cn_type") == "FaceSwap" for p in (c[1].get("image_prompts") or []))
            ]
            self.assertEqual(len(faceswap_attempts), 1)
            self.assertIn("CharIP", assets[0].provider)
            self.assertIn("SceneIP", assets[1].provider)


if __name__ == "__main__":
    unittest.main()
