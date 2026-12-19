from __future__ import annotations

import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

import src.profiles as profiles_mod
from src.config import AppConfig
from src.music_generator import MUSIC_MOODS, _synthesize_ambient_chord_track
from src.scheduler import _resolve_voice_for_item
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

    def test_english_and_spanish_profile_generation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_profiles_dir = Path(tmp) / "profiles"
            tmp_profiles_file = tmp_profiles_dir / "profiles.json"
            with (
                mock.patch.object(profiles_mod, "PROFILES_DIR", tmp_profiles_dir),
                mock.patch.object(profiles_mod, "PROFILES_FILE", tmp_profiles_file),
            ):
                en_bible = profiles_mod.create_profile(
                    {
                        "name": "Bible Stories US",
                        "niche_key": "biblico",
                        "language": "en-US",
                    }
                )
                self.assertEqual(en_bible.language, "en-US")
                self.assertEqual(en_bible.default_voice, "en-US-ChristopherNeural")
                self.assertIn("#biblestories", en_bible.default_hashtags)
                self.assertTrue(any("follow the channel" in c.lower() for c in en_bible.cta_examples))
                self.assertEqual(profiles_mod.get_language_meta("en-US")["youtube_lang"], "en")

                cfg = AppConfig.from_env()
                en_bible.apply_to_config(cfg)
                self.assertEqual(cfg.language, "en-US")
                style = get_visual_style("3d")

                sys_prompt = _build_system_prompt(style=style, target_duration=72, config=cfg)
                self.assertIn("English (US)", sys_prompt)
                self.assertIn("follow the channel", sys_prompt.lower())
                self.assertNotIn("Português do Brasil", sys_prompt)

                user_prompt = _build_user_prompt(
                    "Daniel na cova dos leões (Daniel 6:16-23)",
                    cfg,
                    {"name": "Choque e Contraste"},
                    {"name": "In Media Res"},
                )
                self.assertIn("English (US)", user_prompt)
                self.assertIn("even if the topic above is in Portuguese", user_prompt)

                v1 = _resolve_voice_for_item(
                    {"source": "autopilot", "scheduled_at": "2026-12-20T12:00"},
                    {"voice": "auto", "voice_locked": False, "daily_times": ["12:00", "19:00"]},
                    en_bible.default_voice,
                    language="en-US",
                )
                v2 = _resolve_voice_for_item(
                    {"source": "autopilot", "scheduled_at": "2026-12-20T19:00"},
                    {"voice": "auto", "voice_locked": False, "daily_times": ["12:00", "19:00"]},
                    en_bible.default_voice,
                    language="en-US",
                )
                self.assertIn(v1, profiles_mod.get_rotation_voices("en-US"))
                self.assertIn(v2, profiles_mod.get_rotation_voices("en-US"))
                self.assertNotEqual(v1, v2)

                es_horror = profiles_mod.create_profile(
                    {
                        "name": "Relatos Oscuros",
                        "niche_key": "terror",
                        "language": "es-ES",
                    }
                )
                self.assertEqual(es_horror.language, "es-ES")
                self.assertEqual(es_horror.default_voice, "es-ES-AlvaroNeural")
                es_cfg = AppConfig.from_env()
                es_horror.apply_to_config(es_cfg)
                es_prompt = _build_system_prompt(style=get_visual_style("3d_sombrio"), target_duration=72, config=es_cfg)
                self.assertIn("Español neutro", es_prompt)
                self.assertIn("TERROR", es_prompt)
                self.assertNotIn("português do brasil", es_prompt.lower())


if __name__ == "__main__":
    unittest.main()
