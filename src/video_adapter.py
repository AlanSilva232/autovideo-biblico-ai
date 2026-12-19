from __future__ import annotations

import json
import re
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import requests

from src.config import AppConfig
from src.models import Scene, VideoScript
from src.pipeline import (
    SCRIPT_FILENAME,
    STATE_FILENAME,
    PipelineResult,
    _atomic_write_json,
    _slugify,
    load_script_json,
    load_state,
    run_video_pipeline,
    script_to_dict,
    update_state,
)
from src.profiles import (
    NICHE_HASHTAGS_BY_LANG,
    ChannelProfile,
    create_profile,
    get_language_meta,
    get_profile,
    get_rotation_voices,
    list_profiles,
    normalize_language,
)
from src.script_generator import _extract_json, _pick_cta_for_config
from src.styles import VISUAL_STYLES
from src.visual_generator import CHARACTER_REF_FILENAME, is_valid_image_file
from src.visual_shots import clamp_shots_per_scene


ROOT_DIR = Path(__file__).resolve().parent.parent
ProgressCallback = Callable[[int, str], None]


def _detect_visual_layout(project_dir: Path, scenes_count: int) -> tuple[int, int]:
    """Retorna (shots_per_scene, valid_images_count) de uma pasta de vídeo existente."""
    visuals_dir = project_dir / "visuals"
    if not visuals_dir.is_dir() or scenes_count <= 0:
        return 0, 0

    # Verifica layout multi-shot (scene_01_shot_01.jpg ... scene_XX_shot_YY.jpg)
    max_shot_found = 0
    for shot_idx in range(1, 5):
        if any(is_valid_image_file(visuals_dir / f"scene_{s:02d}_shot_{shot_idx:02d}.jpg") for s in range(1, scenes_count + 1)):
            max_shot_found = shot_idx

    if max_shot_found >= 2:
        valid = 0
        for s in range(1, scenes_count + 1):
            for sh in range(1, max_shot_found + 1):
                p = visuals_dir / f"scene_{s:02d}_shot_{sh:02d}.jpg"
                legacy = visuals_dir / f"scene_{s:02d}.jpg"
                if is_valid_image_file(p) or (sh == 1 and is_valid_image_file(legacy)):
                    valid += 1
        return max_shot_found, valid

    # Layout 1 imagem por cena (scene_01.jpg ou scene_01_shot_01.jpg)
    valid = 0
    for s in range(1, scenes_count + 1):
        p_shot = visuals_dir / f"scene_{s:02d}_shot_01.jpg"
        p_legacy = visuals_dir / f"scene_{s:02d}.jpg"
        if is_valid_image_file(p_shot) or is_valid_image_file(p_legacy):
            valid += 1
    return (1 if valid > 0 else 0), valid


def _find_existing_adaptation(
    target_output_dir: Path,
    source_profile_id: str,
    source_folder: str,
) -> Path | None:
    """Procura no perfil de destino uma pasta já adaptada a partir de (source_profile_id, source_folder)."""
    if not target_output_dir.is_dir():
        return None
    for folder in sorted(target_output_dir.iterdir(), reverse=True):
        if not folder.is_dir():
            continue
        state = load_state(folder)
        meta = state.get("adapted_from")
        if (
            isinstance(meta, dict)
            and str(meta.get("profile_id") or "") == source_profile_id
            and str(meta.get("folder") or "") == source_folder
        ):
            return folder
    return None


def list_adaptable_videos(
    source_profile_id: str,
    target_profile_id: str | None = None,
) -> list[dict[str, Any]]:
    """Lista vídeos da origem que possuem script.json + imagens completas prontas para reutilização."""
    src_prof = get_profile(source_profile_id)
    tgt_prof = get_profile(target_profile_id) if target_profile_id else None
    out_dir = src_prof.output_dir
    if not out_dir.is_dir():
        return []

    items: list[dict[str, Any]] = []
    for folder in sorted(out_dir.iterdir(), key=lambda p: p.name, reverse=True):
        if not folder.is_dir():
            continue
        script = load_script_json(folder / SCRIPT_FILENAME)
        if script is None or not script.scenes:
            continue
        scenes_count = len(script.scenes)
        shots_per_scene, valid_imgs = _detect_visual_layout(folder, scenes_count)
        expected_imgs = scenes_count * max(1, shots_per_scene)
        if shots_per_scene <= 0 or valid_imgs < expected_imgs:
            continue

        adapted_dir = (
            _find_existing_adaptation(tgt_prof.output_dir, src_prof.id, folder.name)
            if tgt_prof and tgt_prof.id != src_prof.id
            else None
        )
        already_done = bool(
            adapted_dir
            and (adapted_dir / "video_final.mp4").is_file()
            and (adapted_dir / "video_final.mp4").stat().st_size > 0
        )
        style_key = (script.visual_style.split(":", 1)[0].strip().lower() if script.visual_style else "") or src_prof.default_style
        items.append(
            {
                "folder": folder.name,
                "title": script.title or folder.name,
                "bible_reference": script.bible_reference,
                "style": style_key,
                "scenes_count": scenes_count,
                "shots_per_scene": shots_per_scene,
                "images_count": valid_imgs,
                "has_final_video": (folder / "video_final.mp4").is_file(),
                "already_adapted": already_done,
                "adapted_folder": adapted_dir.name if adapted_dir else "",
            }
        )
    return items


def ensure_english_profile_from(source_profile_id: str) -> ChannelProfile:
    """Retorna um perfil en-US compatível (ou cria um novo clonando o nicho/estilo do perfil de origem)."""
    src = get_profile(source_profile_id)
    for prof in list_profiles():
        if normalize_language(prof.language) == "en-US" and prof.niche_key == src.niche_key:
            return prof

    en_meta = get_language_meta("en-US")
    base_name = f"{src.name} (EN)" if "(EN)" not in src.name.upper() else src.name
    en_tags = NICHE_HASHTAGS_BY_LANG.get("en-US", {}).get(src.niche_key) or ["#stories", "#shorts", "#viral"]
    return create_profile(
        {
            "name": base_name,
            "handle": "",
            "niche_key": src.niche_key,
            "language": "en-US",
            "emoji": src.emoji or "🌎",
            "niche_description": src.niche_description,
            "tone_instructions": (
                "Cinematic, high-retention storytelling written natively in English (US), "
                "with dramatic pacing and punchy scroll-stopping hooks."
            ),
            "default_style": src.default_style,
            "music_mood": src.music_mood,
            "default_voice": en_meta["default_voice"],
            "tts_rate": src.tts_rate,
            "tts_pitch": src.tts_pitch,
            "caption_highlight_color": src.caption_highlight_color,
            "show_top_badge": src.show_top_badge,
            "default_hashtags": en_tags,
        }
    )


def _build_translation_prompts(
    source_script: VideoScript,
    target_config: AppConfig,
) -> tuple[str, str]:
    lang = normalize_language(getattr(target_config, "language", "en-US"))
    lang_name = get_language_meta(lang)["llm_name"]
    niche_key = (getattr(target_config, "niche_key", "biblico") or "biblico").strip().lower()
    cta = _pick_cta_for_config(target_config)
    show_badge = bool(getattr(target_config, "show_top_badge", niche_key == "biblico"))
    default_tags = list(getattr(target_config, "default_hashtags", []) or [])
    fallback_tags = default_tags or NICHE_HASHTAGS_BY_LANG.get(lang, {}).get(niche_key) or ["#stories", "#shorts"]
    tags_json = json.dumps(fallback_tags[:5], ensure_ascii=False)
    n_scenes = len(source_script.scenes)

    badge_rule = (
        f'- Translate and localize "bible_reference" properly into {lang_name} '
        '(e.g., "Atos 16:25-34" -> "Acts 16:25-34", "Gênesis 6:14-7:16" -> "Genesis 6:14-7:16", "2 Reis 7:3-10" -> "2 Kings 7:3-10").'
        if show_badge
        else '- Leave "bible_reference" as empty string "".'
    )

    system_prompt = f"""You are an elite viral short-form video localization scriptwriter (TikTok, YouTube Shorts, Instagram Reels).
Your job is to translate and NATIVELY ADAPT an existing {n_scenes}-scene vertical video script into {lang_name}, keeping 100% scene-by-scene visual sync with the existing artwork.

STRICT RULES:
1. Return ONLY a valid JSON object with no text outside the JSON.
2. Write 100% of "title", "bible_reference", "description", "hashtags", and every scene's "narration" natively and idiomatically in {lang_name} (ZERO words left in the source language!).
3. Keep EXACTLY {n_scenes} scenes in the EXACT same order (Scene 1..{n_scenes}), matching the exact visual moment of each scene so the already-rendered images stay perfectly synced!
4. SCENE 1 SCROLL-STOPPER HOOK RULE:
   - Make Scene 1 Sentence 1 razor-sharp, concrete, and ONLY 6 to 11 words (under 2.5 seconds spoken) — pure shock, tension, or contrast!
   - NEVER open with "What would you do if", "Everything seemed", "Did you know", "Once upon a time", or slow weather/scenery descriptions.
   - Follow immediately with a curiosity-loop sentence that pulls the viewer straight into the story.
5. Keep each scene's spoken length similar to the original (~25 to 40 words, 2 to 3 vivid sentences) so total video pacing stays around 65–85 seconds.
6. In the final scene (Scene {n_scenes}), deliver the closing takeaway/twist and end naturally (without mentioning any channel name) with this CTA: "{cta}"
7. {badge_rule}
8. NEVER include emojis, asterisks, stage directions, or verse numbers inside "narration".

EXACT JSON FORMAT:
{{
  "title": "Punchy viral title in {lang_name} (max 60 chars)",
  "bible_reference": "Localized Scripture reference or empty string",
  "description": "Short engaging description in {lang_name} for Shorts/TikTok/Reels",
  "hashtags": {tags_json},
  "scenes": [
    {{
      "index": 1,
      "narration": "Punchy 6-11 word hook sentence. Second sentence opening an irresistible curiosity loop."
    }}
  ]
}}
"""

    source_payload = {
        "title": source_script.title,
        "topic": source_script.topic,
        "bible_reference": source_script.bible_reference,
        "description": source_script.description,
        "scenes": [
            {
                "index": s.index,
                "narration": s.narration,
                "visual_context": s.image_prompt[:220],
            }
            for s in source_script.scenes
        ],
    }
    user_prompt = (
        f"Target language: {lang_name}\n"
        f"Niche: {niche_key}\n"
        f"Translate and adapt ALL {n_scenes} scenes below into natural, high-retention {lang_name} "
        "keeping exact visual sync with each scene:\n\n"
        f"{json.dumps(source_payload, ensure_ascii=False, indent=2)}\n\n"
        "Return ONLY the valid JSON."
    )
    return system_prompt, user_prompt


def _parse_translated_script(
    source_script: VideoScript,
    data: dict[str, Any],
    target_config: AppConfig,
) -> VideoScript:
    raw_scenes = [item for item in (data.get("scenes") or []) if isinstance(item, dict)]
    if len(raw_scenes) != len(source_script.scenes):
        raise ValueError(
            f"Tradução retornou {len(raw_scenes)} cena(s), mas o vídeo original possui {len(source_script.scenes)}."
        )

    translated_scenes: list[Scene] = []
    for orig, item in zip(source_script.scenes, raw_scenes):
        narration = re.sub(r"\s+", " ", str(item.get("narration") or "").strip())
        if not narration:
            raise ValueError(f"Cena {orig.index} veio com narração vazia na tradução.")
        translated_scenes.append(
            Scene(
                index=orig.index,
                narration=narration,
                image_prompt=orig.image_prompt,
                stock_query=orig.stock_query,
                has_protagonist=orig.has_protagonist,
            )
        )

    lang = normalize_language(getattr(target_config, "language", "en-US"))
    niche_key = (getattr(target_config, "niche_key", "biblico") or "biblico").strip().lower()
    fallback_tags = (
        list(getattr(target_config, "default_hashtags", []) or [])
        or NICHE_HASHTAGS_BY_LANG.get(lang, {}).get(niche_key)
        or ["#stories", "#shorts"]
    )
    hashtags = [
        h if str(h).startswith("#") else f"#{h}"
        for h in (data.get("hashtags") or fallback_tags)
        if str(h).strip()
    ]
    show_badge = bool(getattr(target_config, "show_top_badge", True))
    bible_ref = str(data.get("bible_reference") or source_script.bible_reference or "").strip() if show_badge else ""
    title = str(data.get("title") or source_script.title).strip()
    description = str(data.get("description") or title).strip()

    return VideoScript(
        topic=title,
        title=title,
        bible_reference=bible_ref,
        character_anchor=source_script.character_anchor,
        narrative_angle=source_script.narrative_angle,
        description=description,
        hashtags=hashtags,
        visual_style=source_script.visual_style,
        scenes=translated_scenes,
    )


def translate_script_for_language(
    source_script: VideoScript,
    target_config: AppConfig,
    demo: bool = False,
) -> tuple[VideoScript, str]:
    """Traduz e adapta um roteiro pronto para o idioma de target_config mantendo sincronia 1:1 das cenas."""
    lang = normalize_language(getattr(target_config, "language", "en-US"))
    if demo:
        demo_data = {
            "title": f"{source_script.title} ({lang})",
            "bible_reference": source_script.bible_reference,
            "description": source_script.description,
            "hashtags": list(getattr(target_config, "default_hashtags", []) or ["#stories", "#shorts"]),
            "scenes": [
                {"index": s.index, "narration": f"[{lang}] {s.narration}"}
                for s in source_script.scenes
            ],
        }
        return _parse_translated_script(source_script, demo_data, target_config), "demo-translate"

    sys_prompt, user_prompt = _build_translation_prompts(source_script, target_config)
    provider = target_config.resolve_llm_provider()
    attempts: list[str] = [provider]
    for fb in ("gemini", "cloudflare", "groq", "pollinations"):
        if fb not in attempts:
            attempts.append(fb)

    errors: list[str] = []
    for p in attempts:
        try:
            if p == "gemini" and target_config.gemini_api_key:
                from google import genai
                from google.genai import types

                client = genai.Client(api_key=target_config.gemini_api_key)
                models = [target_config.gemini_model]
                for fb_m in ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.8-flash", "gemini-3.5-flash"):
                    if fb_m not in models:
                        models.append(fb_m)
                last_g_err: Exception | None = None
                for m in models:
                    try:
                        resp = client.models.generate_content(
                            model=m,
                            contents=user_prompt,
                            config=types.GenerateContentConfig(
                                system_instruction=sys_prompt,
                                response_mime_type="application/json",
                                temperature=0.72,
                            ),
                        )
                        if not resp.text:
                            raise RuntimeError(f"Gemini ({m}) retornou resposta vazia.")
                        parsed = _parse_translated_script(source_script, _extract_json(resp.text), target_config)
                        return parsed, f"gemini ({m})"
                    except Exception as exc:
                        last_g_err = exc
                        time.sleep(1.0)
                raise RuntimeError(f"Gemini falhou: {last_g_err}")

            if p == "cloudflare" and target_config.cloudflare_api_token:
                account_id = target_config.cloudflare_account_id
                if not account_id:
                    acc_resp = requests.get(
                        "https://api.cloudflare.com/client/v4/accounts",
                        headers={"Authorization": f"Bearer {target_config.cloudflare_api_token}"},
                        timeout=20,
                    )
                    acc_resp.raise_for_status()
                    accs = acc_resp.json().get("result") or []
                    if not accs:
                        raise RuntimeError("Nenhuma conta Cloudflare encontrada.")
                    account_id = str(accs[0]["id"])
                    target_config.cloudflare_account_id = account_id

                resp = requests.post(
                    f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/@cf/meta/llama-3.3-70b-instruct-fp8-fast",
                    headers={
                        "Authorization": f"Bearer {target_config.cloudflare_api_token}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "temperature": 0.72,
                        "max_tokens": 2500,
                        "messages": [
                            {"role": "system", "content": sys_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                    },
                    timeout=60,
                )
                resp.raise_for_status()
                res_obj = resp.json().get("result") or {}
                content = (
                    res_obj["response"]
                    if isinstance(res_obj.get("response"), str)
                    else (((res_obj.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
                )
                return (
                    _parse_translated_script(source_script, _extract_json(content), target_config),
                    "cloudflare (llama-3.3-70b)",
                )

            if p == "groq" and target_config.groq_api_key:
                resp = requests.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {target_config.groq_api_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": target_config.groq_model,
                        "temperature": 0.72,
                        "response_format": {"type": "json_object"},
                        "messages": [
                            {"role": "system", "content": sys_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                    },
                    timeout=60,
                )
                resp.raise_for_status()
                content = resp.json()["choices"][0]["message"]["content"]
                return (
                    _parse_translated_script(source_script, _extract_json(content), target_config),
                    f"groq ({target_config.groq_model})",
                )

            if p == "pollinations":
                resp = requests.post(
                    "https://text.pollinations.ai/openai",
                    headers={"Content-Type": "application/json"},
                    json={
                        "model": "openai-fast",
                        "temperature": 0.72,
                        "messages": [
                            {"role": "system", "content": sys_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                    },
                    timeout=75,
                )
                resp.raise_for_status()
                content = ((resp.json().get("choices") or [{}])[0].get("message") or {}).get("content") or ""
                return (
                    _parse_translated_script(source_script, _extract_json(content), target_config),
                    "pollinations-llm",
                )
        except Exception as exc:
            errors.append(f"{p}: {exc}")
            continue

    raise RuntimeError(f"Nenhum provedor conseguiu traduzir o roteiro. Detalhes: {' | '.join(errors)}")


def _copy_visuals_reuse(source_dir: Path, target_dir: Path, force: bool = False) -> int:
    """Copia as imagens já prontas de source_dir/visuals para target_dir/visuals sem regerar nada."""
    src_visuals = source_dir / "visuals"
    dst_visuals = target_dir / "visuals"
    if not src_visuals.is_dir():
        raise FileNotFoundError(f"Pasta visuals/ não encontrada em {source_dir}")
    dst_visuals.mkdir(parents=True, exist_ok=True)

    copied = 0
    for item in sorted(src_visuals.iterdir()):
        if not item.is_file():
            continue
        if item.suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp", ".mp4"):
            continue
        dst = dst_visuals / item.name
        if not force and dst.is_file() and dst.stat().st_size == item.stat().st_size:
            copied += 1
            continue
        shutil.copy2(item, dst)
        copied += 1
    if copied == 0:
        raise RuntimeError(f"Nenhuma imagem válida encontrada em {src_visuals}")
    return copied


def adapt_existing_video(
    *,
    source_profile_id: str,
    source_folder: str,
    target_profile_id: str,
    voice: str | None = None,
    music_enabled: bool = True,
    force: bool = False,
    offline: bool = False,
    on_progress: ProgressCallback | None = None,
    env_path: Path | None = None,
) -> PipelineResult:
    """Reutiliza um vídeo pronto (imagens já geradas) adaptando roteiro, voz e legendas para outro idioma/perfil."""
    clean_folder = (source_folder or "").strip()
    if not clean_folder or "/" in clean_folder or "\\" in clean_folder or ".." in clean_folder:
        raise ValueError("Nome de pasta de origem inválido.")

    src_prof = get_profile(source_profile_id)
    tgt_prof = get_profile(target_profile_id)
    if src_prof.id == tgt_prof.id:
        raise ValueError("Escolha um perfil de destino diferente do perfil de origem (ex.: um perfil em Inglês).")

    src_root = src_prof.output_dir.resolve()
    source_dir = (src_root / clean_folder).resolve()
    if source_dir.parent != src_root or not source_dir.is_dir():
        raise FileNotFoundError(f"Pasta de vídeo de origem não encontrada: {clean_folder}")

    source_script = load_script_json(source_dir / SCRIPT_FILENAME)
    if source_script is None or not source_script.scenes:
        raise ValueError(f"script.json ausente ou inválido em {clean_folder}")

    shots_per_scene, valid_imgs = _detect_visual_layout(source_dir, len(source_script.scenes))
    expected_imgs = len(source_script.scenes) * max(1, shots_per_scene)
    if shots_per_scene <= 0 or valid_imgs < expected_imgs:
        raise RuntimeError(
            f"Imagens incompletas em {clean_folder} ({valid_imgs}/{expected_imgs}). "
            "Gere as imagens primeiro antes de adaptar."
        )

    def emit(pct: int, msg: str) -> None:
        if on_progress:
            on_progress(pct, msg)

    tgt_prof.ensure_dirs()
    target_config = AppConfig.from_env(env_path if env_path is not None else (ROOT_DIR / ".env"))
    tgt_prof.apply_to_config(target_config)
    target_config.music_dir = ROOT_DIR / "assets" / "music"
    target_config.music_enabled = bool(music_enabled)
    target_config.visual_shots_per_scene = clamp_shots_per_scene(shots_per_scene, default=2)

    src_style = source_script.visual_style.split(":", 1)[0].strip().lower() if source_script.visual_style else ""
    if src_style in VISUAL_STYLES:
        target_config.visual_style = src_style
    if voice and voice.strip() and voice.strip().lower() != "alternar":
        target_config.tts_voice = voice.strip()

    lang_short = normalize_language(target_config.language).split("-")[0].lower()
    existing_dir = _find_existing_adaptation(tgt_prof.output_dir, src_prof.id, clean_folder)
    if existing_dir is not None:
        target_dir = existing_dir
    else:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        target_dir = tgt_prof.output_dir / f"{lang_short}_{ts}_{_slugify(source_script.title or clean_folder, max_len=40)}"
    target_dir.mkdir(parents=True, exist_ok=True)

    emit(8, f"1/3 Reaproveitando {valid_imgs} imagens prontas de '{source_script.title}' (0 imagens regeradas)...")
    copied_count = _copy_visuals_reuse(source_dir, target_dir, force=force)
    emit(16, f"Imagens copiadas com sucesso ({copied_count} arquivos, incluindo {CHARACTER_REF_FILENAME} se presente).")

    # Etapa de tradução do roteiro (retomável: reaproveita script.json traduzido se já existir)
    target_script_path = target_dir / SCRIPT_FILENAME
    translated_script = None if force else load_script_json(target_script_path)
    llm_used = "existing"
    if translated_script is None:
        lang_label = get_language_meta(target_config.language)["llm_name"]
        emit(20, f"2/3 Traduzindo e adaptando roteiro ({len(source_script.scenes)} cenas) para {lang_label}...")
        translated_script, llm_used = translate_script_for_language(
            source_script,
            target_config,
            demo=offline,
        )
        _atomic_write_json(target_script_path, script_to_dict(translated_script, target_config.visual_style))
        update_state(
            target_dir,
            "script",
            "done",
            topic=translated_script.topic,
            title=translated_script.title,
            bible_reference=translated_script.bible_reference,
            scenes=len(translated_script.scenes),
            llm_used=llm_used,
            reused=False,
        )

    # Grava metadado adapted_from no state.json para rastrear deduplicação
    state = load_state(target_dir)
    state["adapted_from"] = {
        "profile_id": src_prof.id,
        "folder": clean_folder,
        "title": source_script.title,
        "target_language": target_config.language,
    }
    _atomic_write_json(target_dir / STATE_FILENAME, state)

    # Renomeia pasta nova usando o título traduzido em inglês para ficar fácil achar no Explorer
    if existing_dir is None and translated_script.title:
        ts_prefix = "_".join(target_dir.name.split("_")[:3])
        desired_dir = target_dir.parent / f"{ts_prefix}_{_slugify(translated_script.title, max_len=44)}"
        if desired_dir != target_dir and not desired_dir.exists():
            try:
                target_dir.rename(desired_dir)
                target_dir = desired_dir
            except OSError:
                pass

    emit(26, f"3/3 Gerando voz {target_config.tts_voice} e renderizando vídeo com imagens reaproveitadas...")
    result = run_video_pipeline(
        topic=translated_script.title,
        config=target_config,
        offline=offline,
        on_progress=on_progress,
        project_dir=target_dir,
        force=False,
        force_script=False,
        visual_mode="existing-only",
    )
    if llm_used != "existing":
        result.llm_used = llm_used
    return result


class AdaptJobState:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.running = False
        self.cancel_requested = False
        self.total_videos = 0
        self.current_index = 0
        self.overall_pct = 0
        self.status_text = "Pronto para adaptar vídeos já prontos para outro idioma."
        self.logs: list[str] = []
        self.completed: list[dict[str, Any]] = []
        self.failed: list[dict[str, Any]] = []

    def start(self, total: int) -> bool:
        with self._lock:
            if self.running:
                return False
            self.running = True
            self.cancel_requested = False
            self.total_videos = total
            self.current_index = 0
            self.overall_pct = 1
            self.status_text = f"Iniciando adaptação de {total} vídeo(s)..."
            self.logs = [f"[{time.strftime('%H:%M:%S')}] Adaptação iniciada ({total} vídeo(s), sem regerar imagens)."]
            self.completed = []
            self.failed = []
            return True

    def request_cancel(self) -> None:
        with self._lock:
            if self.running:
                self.cancel_requested = True
                self.logs.append(f"[{time.strftime('%H:%M:%S')}] Cancelamento solicitado — encerrará após o vídeo atual.")

    def is_cancel_requested(self) -> bool:
        with self._lock:
            return self.cancel_requested

    def update_step(self, video_idx: int, video_pct: int, msg: str) -> None:
        with self._lock:
            self.current_index = video_idx
            clamped = max(0, min(100, video_pct))
            done_before = max(0, video_idx - 1)
            total = max(1, self.total_videos)
            self.overall_pct = min(99, int(((done_before + clamped / 100.0) / total) * 100))
            self.status_text = f"Vídeo {video_idx}/{total} ({clamped}%): {msg}"
            self.logs.append(f"[{time.strftime('%H:%M:%S')}] [A{video_idx}/{total}] {msg}")
            if len(self.logs) > 120:
                self.logs = self.logs[-120:]

    def log(self, msg: str) -> None:
        with self._lock:
            self.logs.append(f"[{time.strftime('%H:%M:%S')}] {msg}")
            if len(self.logs) > 120:
                self.logs = self.logs[-120:]

    def record_success(self, info: dict[str, Any]) -> None:
        with self._lock:
            self.completed.append(info)

    def record_failure(self, info: dict[str, Any]) -> None:
        with self._lock:
            self.failed.append(info)

    def finish(self, summary: str) -> None:
        with self._lock:
            self.running = False
            self.overall_pct = 100 if not self.cancel_requested else self.overall_pct
            self.status_text = summary
            self.logs.append(f"[{time.strftime('%H:%M:%S')}] {summary}")

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "running": self.running,
                "cancel_requested": self.cancel_requested,
                "total_videos": self.total_videos,
                "current_index": self.current_index,
                "overall_pct": self.overall_pct,
                "status_text": self.status_text,
                "logs": list(self.logs),
                "completed": list(self.completed),
                "failed": list(self.failed),
            }


def run_adapt_batch(
    params: dict[str, Any],
    adapt_state: AdaptJobState,
    on_external_progress: Callable[[int, str], None] | None = None,
    on_external_running: Callable[[bool], None] | None = None,
) -> None:
    """Executa em lote a adaptação de 1 ou vários vídeos prontos para outro perfil/idioma."""
    import urllib.parse

    if on_external_running:
        on_external_running(True)

    try:
        source_profile_id = str(params.get("source_profile_id") or "biblico").strip()
        target_profile_id = str(params.get("target_profile_id") or "").strip()
        if not target_profile_id:
            tgt_prof = ensure_english_profile_from(source_profile_id)
            target_profile_id = tgt_prof.id
        else:
            tgt_prof = get_profile(target_profile_id)

        folders = [str(f).strip() for f in (params.get("folders") or []) if str(f).strip()]
        voice_choice = str(params.get("voice") or "alternar").strip()
        music_enabled = bool(params.get("music", True))
        force = bool(params.get("force", False))
        offline = bool(params.get("offline", False))

        rotation_voices = get_rotation_voices(tgt_prof.language) or (tgt_prof.default_voice,)

        for idx, folder in enumerate(folders, start=1):
            if adapt_state.is_cancel_requested():
                adapt_state.log("Adaptação interrompida pelo usuário.")
                break

            chosen_voice = (
                rotation_voices[(idx - 1) % len(rotation_voices)]
                if (not voice_choice or voice_choice.lower() == "alternar")
                else voice_choice
            )

            def _on_prog(pct: int, msg: str, v_idx: int = idx) -> None:
                adapt_state.update_step(v_idx, pct, msg)
                if on_external_progress:
                    on_external_progress(pct, f"[Adaptar {v_idx}/{len(folders)}] {msg}")

            try:
                res = adapt_existing_video(
                    source_profile_id=source_profile_id,
                    source_folder=folder,
                    target_profile_id=target_profile_id,
                    voice=chosen_voice,
                    music_enabled=music_enabled,
                    force=force,
                    offline=offline,
                    on_progress=_on_prog,
                )
                rel_url = (
                    f"/profile-output/{urllib.parse.quote(tgt_prof.id)}/"
                    f"{urllib.parse.quote(res.project_dir.name)}/video_final.mp4"
                )
                adapt_state.record_success(
                    {
                        "index": idx,
                        "source_folder": folder,
                        "target_profile_id": tgt_prof.id,
                        "folder": res.project_dir.name,
                        "title": res.script.title,
                        "bible_reference": res.script.bible_reference,
                        "voice": chosen_voice,
                        "duration": round(res.duration_seconds, 1),
                        "url": rel_url,
                    }
                )
                adapt_state.update_step(idx, 100, f"Pronto ({tgt_prof.language}): {res.script.title}")
            except Exception as exc:
                adapt_state.record_failure(
                    {
                        "index": idx,
                        "source_folder": folder,
                        "error": str(exc),
                    }
                )
                adapt_state.log(f"ERRO ao adaptar '{folder}': {exc}")

        snap = adapt_state.snapshot()
        ok_n = len(snap["completed"])
        fail_n = len(snap["failed"])
        summary = f"Adaptação concluída! {ok_n}/{len(folders)} vídeo(s) prontos em {tgt_prof.name} ({tgt_prof.language})" + (
            f" ({fail_n} com erro)." if fail_n else "!"
        )
        adapt_state.finish(summary)
    except Exception as exc:
        adapt_state.finish(f"Erro na adaptação: {exc}")
    finally:
        if on_external_running:
            on_external_running(False)
