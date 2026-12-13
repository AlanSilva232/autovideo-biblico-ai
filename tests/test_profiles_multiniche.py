from __future__ import annotations

import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

import src.profiles as profiles_mod
from src.config import AppConfig
from src.music_generator import MUSIC_MOODS, _synthesize_ambient_chord_track
from src.script_generator import _build_system_prompt, _build_user_prompt, pick_next_topic
from src.styles import VISUAL_STYLES, get_visual_style
from src.visual_generator import FOOOCUS_STYLE_MAP, FOOOCUS_STYLE_NEGATIVE, FOOOCUS_STYLE_PREFIX


class MultiNicheProfilesTest(unittest.TestCase):
    def test_profile_isolation_and_crud(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_profiles_dir = Path(tmp) / "profiles"
            tmp_profiles_file = tmp_profiles_dir / "profiles.json"
            with (
                mock.patch.object(profiles_mod, "PROFILES_DIR", tmp_profiles_dir),
                mock.patch.object(profiles_mod, "PROFILES_FILE", tmp_profiles_file),
            ):
                initial = profiles_mod.list_profiles()
                self.assertEqual(len(initial), 1)
                self.assertEqual(initial[0].id, "biblico")
                self.assertTrue(initial[0].legacy_root_paths)
                self.assertEqual(initial[0].output_dir, profiles_mod.ROOT_DIR / "output")

                horror = profiles_mod.create_profile(
                    {
                        "name": "Contos Sombrios",
                        "handle": "@contossombrios",
                        "niche_key": "terror",
                        "seed_topics": "A casa sem janelas\nO trem das 3h",
                    }
                )
                self.assertEqual(horror.id, "contos_sombrios")
                self.assertFalse(horror.legacy_root_paths)
                self.assertEqual(horror.default_style, "3d_sombrio")
                self.assertEqual(horror.music_mood, "terror")
                self.assertTrue(horror.output_dir.exists())
                self.assertTrue(horror.credentials_dir.exists())
                self.assertNotEqual(horror.output_dir, initial[0].output_dir)
                self.assertNotEqual(horror.credentials_dir, initial[0].credentials_dir)

                updated = profiles_mod.update_profile(horror.id, {"caption_highlight_color": "#FF2222"})
                self.assertEqual(updated.caption_highlight_color, "#FF2222")

                with self.assertRaises(ValueError):
                    profiles_mod.delete_profile("biblico")

                self.assertTrue(profiles_mod.delete_profile(horror.id))
                self.assertEqual(len(profiles_mod.list_profiles()), 1)

    def test_niche_topic_and_summarize_prompt(self) -> None:
        cfg = AppConfig.from_env()
        prof = profiles_mod.ChannelProfile.from_dict(
            {
                "id": "noite_sombria",
                "name": "Noite Sombria",
                "niche_key": "terror",
                "default_style": "3d_sombrio",
                "music_mood": "terror",
                "show_top_badge": False,
            }
        )
        with tempfile.TemporaryDirectory() as tmp:
            cfg.output_dir = Path(tmp)
            prof.apply_to_config(cfg)
            picked = pick_next_topic(Path(tmp) / "historico.json", config=cfg)
            self.assertIn(picked, profiles_mod.NICHE_SEED_TOPICS["terror"])

            style = get_visual_style("3d_sombrio")
            sys_prompt = _build_system_prompt(
                style=style,
                target_duration=72,
                channel_name=prof.name,
                config=cfg,
                source_text="Um vigia noturno entrou na sala trancada e ouviu alguém chamando seu nome.",
            )
            self.assertIn("MODO RESUMO / ADAPTAÇÃO DE HISTÓRIA", sys_prompt)
            self.assertIn("TERROR", sys_prompt)
            self.assertNotIn("HISTÓRIAS BÍBLICAS", sys_prompt)

            user_prompt = _build_user_prompt(
                "O Vigia da Sala 4",
                cfg,
                {"name": "Gancho Teste"},
                {"name": "In Media Res"},
                source_text="Texto longo da história sombria aqui.",
            )
            self.assertIn("HISTÓRIA / TEXTO-BASE PARA RESUMIR", user_prompt)
            self.assertIn("Texto longo da história sombria aqui.", user_prompt)

    def test_all_styles_and_fooocus_maps_aligned(self) -> None:
        expected = {"3d", "3d_sombrio", "terror_gotico", "noir", "ilustracao", "realista", "pintura"}
        self.assertTrue(expected.issubset(set(VISUAL_STYLES.keys())))
        for key in expected:
            self.assertIn(key, FOOOCUS_STYLE_MAP)
            self.assertIn(key, FOOOCUS_STYLE_PREFIX)
            self.assertIn(key, FOOOCUS_STYLE_NEGATIVE)

    def test_all_music_moods_synthesize_valid_wav(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for mood in MUSIC_MOODS:
                wav_path = Path(tmp) / f"test_{mood}.wav"
                _synthesize_ambient_chord_track(wav_path, duration=3.0, mood=mood, sample_rate=22050)
                self.assertTrue(wav_path.is_file())
                with wave.open(str(wav_path), "rb") as wf:
                    self.assertEqual(wf.getnchannels(), 2)
                    self.assertGreater(wf.getnframes(), 40000)


if __name__ == "__main__":
    unittest.main()
