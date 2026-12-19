from __future__ import annotations

import json
import re
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from src.config import AppConfig

# Imports pesados (pipeline/publicadores) são preguiçosos dentro das funções:
# assim a agenda pode ser lida/testada sem MoviePy/Google instalados e sem rede.


ROOT_DIR = Path(__file__).resolve().parent.parent
OUTPUT_DIR = ROOT_DIR / "output"
AGENDA_PATH = OUTPUT_DIR / "agenda.json"
AUTOPILOT_PATH = OUTPUT_DIR / "piloto_config.json"

VALID_PLATFORMS = ("youtube", "tiktok", "kwai")
AUTOPILOT_VOICES = ("pt-BR-AntonioNeural", "pt-BR-FranciscaNeural")

DEFAULT_AUTOPILOT: dict[str, Any] = {
    "enabled": False,
    "daily_times": ["12:00", "19:00"],
    "platforms": ["youtube", "tiktok", "kwai"],
    "style": "3d",
    "voice": "auto",
    "voice_locked": False,
    "duration": 72,
    "music": True,
    "lead_minutes": 18,
}

_STATE_LOCK = threading.Lock()


def _parse_local_dt(iso_str: str) -> datetime:
    cleaned = iso_str.strip().replace("Z", "")
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(cleaned[:19], fmt)
        except ValueError:
            continue
    return datetime.fromisoformat(cleaned)


def _local_now() -> datetime:
    return datetime.now()


def _load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _resolve_profile_ctx(profile_id: str | None = None):
    from src.profiles import DEFAULT_PROFILE_ID, get_profile

    if not profile_id or profile_id == DEFAULT_PROFILE_ID:
        prof = get_profile(DEFAULT_PROFILE_ID)
        return prof, OUTPUT_DIR, AGENDA_PATH, AUTOPILOT_PATH, prof.credentials_dir
    prof = get_profile(profile_id)
    prof.ensure_dirs()
    return prof, prof.output_dir, prof.agenda_path, prof.autopilot_path, prof.credentials_dir


def get_autopilot_config(profile_id: str | None = None) -> dict[str, Any]:
    prof, _out_dir, _ag_path, ap_path, _cred_dir = _resolve_profile_ctx(profile_id)
    with _STATE_LOCK:
        saved = _load_json(ap_path, {})
        merged = dict(DEFAULT_AUTOPILOT)
        merged["style"] = prof.default_style or merged["style"]
        if isinstance(saved, dict):
            merged.update(saved)
        return merged


def save_autopilot_config(updates: dict[str, Any], profile_id: str | None = None) -> dict[str, Any]:
    prof, _out_dir, _ag_path, ap_path, _cred_dir = _resolve_profile_ctx(profile_id)
    with _STATE_LOCK:
        current = _load_json(ap_path, {})
        cfg = dict(DEFAULT_AUTOPILOT)
        cfg["style"] = prof.default_style or cfg["style"]
        if isinstance(current, dict):
            cfg.update(current)

        if "enabled" in updates:
            cfg["enabled"] = bool(updates["enabled"])
        if "daily_times" in updates:
            raw_times = updates["daily_times"]
            if isinstance(raw_times, str):
                raw_times = [t.strip() for t in raw_times.split(",") if t.strip()]
            valid_times = sorted(
                {t for t in raw_times if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(t).strip())}
            )
            if valid_times:
                cfg["daily_times"] = valid_times
        if "platforms" in updates:
            plats = [p for p in updates["platforms"] if p in VALID_PLATFORMS]
            cfg["platforms"] = plats or ["youtube"]
        if "style" in updates and str(updates["style"]).strip():
            cfg["style"] = str(updates["style"]).strip().lower()
        if "voice" in updates and str(updates["voice"]).strip():
            v = str(updates["voice"]).strip()
            cfg["voice"] = v
            cfg["voice_locked"] = v.lower() != "auto"
        if "voice_locked" in updates:
            cfg["voice_locked"] = bool(updates["voice_locked"])
        if "duration" in updates:
            cfg["duration"] = max(35, min(110, int(updates["duration"])))
        if "music" in updates:
            cfg["music"] = bool(updates["music"])
        if "lead_minutes" in updates:
            cfg["lead_minutes"] = max(5, min(60, int(updates["lead_minutes"])))

        _save_json(ap_path, cfg)
        return cfg


def list_agenda(profile_id: str | None = None) -> list[dict[str, Any]]:
    _prof, _out_dir, ag_path, _ap_path, _cred_dir = _resolve_profile_ctx(profile_id)
    with _STATE_LOCK:
        items = _load_json(ag_path, [])
        if not isinstance(items, list):
            return []
        return sorted(items, key=lambda x: str(x.get("scheduled_at", "")), reverse=False)


def _write_agenda(items: list[dict[str, Any]], agenda_path: Path | None = None) -> None:
    _save_json(agenda_path or AGENDA_PATH, items)


def _read_video_metadata(folder_name: str, output_dir: Path | None = None) -> dict[str, Any]:
    base_out = output_dir or OUTPUT_DIR
    folder = base_out / folder_name
    mp4 = folder / "video_final.mp4"
    if not mp4.exists():
        raise FileNotFoundError(f"Vídeo não encontrado em {folder / 'video_final.mp4'}")

    meta = {
        "title": folder_name,
        "description": "História cinematográfica.",
        "hashtags": ["#historias", "#shorts"],
        "bible_reference": "",
        "topic": folder_name,
    }
    script_json = folder / "script.json"
    if script_json.exists():
        try:
            data = json.loads(script_json.read_text(encoding="utf-8"))
            meta["title"] = data.get("title") or meta["title"]
            meta["description"] = data.get("description") or meta["description"]
            meta["hashtags"] = data.get("hashtags") or meta["hashtags"]
            meta["bible_reference"] = data.get("bible_reference") or ""
            meta["topic"] = data.get("topic") or meta["topic"]
        except Exception:
            pass
    return meta


def add_schedule_item(
    scheduled_at: str,
    platforms: list[str],
    folder: str | None = None,
    topic: str | None = None,
    source: str = "manual",
    slot_key: str | None = None,
    profile_id: str | None = None,
) -> dict[str, Any]:
    """Adiciona um agendamento manual (vídeo já existente ou novo) ou automático à fila do perfil."""
    prof, out_dir, ag_path, _ap_path, _cred_dir = _resolve_profile_ctx(profile_id)
    dt = _parse_local_dt(scheduled_at)
    iso_local = dt.strftime("%Y-%m-%dT%H:%M")
    clean_plats = [p for p in platforms if p in VALID_PLATFORMS]
    if not clean_plats:
        raise ValueError("Selecione pelo menos uma plataforma (youtube, tiktok ou kwai).")

    title = (topic or f"História inédita — {prof.name} (será gerada automaticamente)").strip()
    description = ""
    hashtags = list(prof.default_hashtags or ["#historias", "#shorts"])
    bible_ref = ""

    if folder:
        meta = _read_video_metadata(folder, output_dir=out_dir)
        title = meta["title"]
        description = meta["description"]
        hashtags = meta["hashtags"]
        bible_ref = meta["bible_reference"]
        topic = meta["topic"]

    item: dict[str, Any] = {
        "id": uuid.uuid4().hex[:10],
        "profile_id": prof.id,
        "source": source,
        "slot_key": slot_key,
        "scheduled_at": iso_local,
        "platforms": clean_plats,
        "folder": folder,
        "topic": topic,
        "title": title,
        "description": description,
        "hashtags": hashtags,
        "bible_reference": bible_ref,
        "status": "scheduled",
        "results": {},
        "created_at": _local_now().strftime("%Y-%m-%d %H:%M:%S"),
    }

    with _STATE_LOCK:
        items = _load_json(ag_path, [])
        if not isinstance(items, list):
            items = []
        items.append(item)
        _write_agenda(items, ag_path)
    return item


def upsert_batch_schedule_item(
    scheduled_at: str,
    platforms: list[str],
    folder: str,
    slot_key: str,
    topic: str | None = None,
    title: str | None = None,
    description: str = "",
    hashtags: list[str] | None = None,
    bible_reference: str = "",
    source: str = "batch_week",
    agenda_path: Path | None = None,
    profile_id: str | None = None,
) -> tuple[dict[str, Any], str]:
    """Cria/atualiza item do lote semanal sem duplicar slot_key.

    Diferente de add_schedule_item, não exige video_final.mp4 ainda: a pasta
    pré-gerada fica associada ao slot para o scheduler não gerar outro vídeo
    na hora de postar. Retorna (item, ação) com ação em
    {'created', 'updated', 'kept_published', 'kept_existing_folder'}.
    """
    dt = _parse_local_dt(scheduled_at)
    iso_local = dt.strftime("%Y-%m-%dT%H:%M")
    clean_plats = [p for p in platforms if p in VALID_PLATFORMS]
    if not clean_plats:
        raise ValueError("Selecione pelo menos uma plataforma (youtube, tiktok ou kwai).")
    if agenda_path is not None:
        path = agenda_path
        resolved_pid = profile_id or "biblico"
    else:
        prof, _out_dir, ag_path, _ap_path, _cred_dir = _resolve_profile_ctx(profile_id)
        path = ag_path
        resolved_pid = prof.id

    with _STATE_LOCK:
        items = _load_json(path, [])
        if not isinstance(items, list):
            items = []
        existing = next((x for x in items if x.get("slot_key") == slot_key), None)
        if existing is not None:
            if existing.get("status") in ("published", "publishing", "partial"):
                return dict(existing), "kept_published"
            existing_folder = str(existing.get("folder") or "")
            if existing_folder and existing_folder != folder:
                return dict(existing), "kept_existing_folder"
            existing.update(
                {
                    "profile_id": resolved_pid,
                    "source": source,
                    "scheduled_at": iso_local,
                    "platforms": clean_plats,
                    "folder": folder,
                    "topic": topic or existing.get("topic"),
                    "title": title or existing.get("title") or topic or "História",
                    "description": description or existing.get("description") or "",
                    "hashtags": hashtags or existing.get("hashtags") or ["#historias", "#shorts"],
                    "bible_reference": bible_reference or existing.get("bible_reference") or "",
                    "status": "scheduled",
                }
            )
            _save_json(path, items)
            return dict(existing), "updated"

        item: dict[str, Any] = {
            "id": uuid.uuid4().hex[:10],
            "profile_id": resolved_pid,
            "source": source,
            "slot_key": slot_key,
            "scheduled_at": iso_local,
            "platforms": clean_plats,
            "folder": folder,
            "topic": topic,
            "title": title or topic or "História",
            "description": description,
            "hashtags": hashtags or ["#historias", "#shorts"],
            "bible_reference": bible_reference,
            "status": "scheduled",
            "results": {},
            "created_at": _local_now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        items.append(item)
        _save_json(path, items)
        return dict(item), "created"


def delete_schedule_item(item_id: str, profile_id: str | None = None) -> bool:
    _prof, _out_dir, ag_path, _ap_path, _cred_dir = _resolve_profile_ctx(profile_id)
    with _STATE_LOCK:
        items = _load_json(ag_path, [])
        if not isinstance(items, list):
            return False
        new_items = [x for x in items if x.get("id") != item_id]
        if len(new_items) == len(items):
            return False
        _write_agenda(new_items, ag_path)
        return True


def _update_item(
    item_id: str,
    updater: Callable[[dict[str, Any]], None],
    profile_id: str | None = None,
) -> dict[str, Any] | None:
    _prof, _out_dir, ag_path, _ap_path, _cred_dir = _resolve_profile_ctx(profile_id)
    with _STATE_LOCK:
        items = _load_json(ag_path, [])
        if not isinstance(items, list):
            return None
        target = None
        for it in items:
            if it.get("id") == item_id:
                updater(it)
                target = dict(it)
                break
        if target is not None:
            _write_agenda(items, ag_path)
        return target


def ensure_autopilot_slots(profile_id: str | None = None) -> list[dict[str, Any]]:
    """Garante que os horários fixos configurados para hoje e amanhã existam na fila quando o piloto está ligado."""
    cfg = get_autopilot_config(profile_id=profile_id)
    if not cfg.get("enabled"):
        return []

    now = _local_now()
    created: list[dict[str, Any]] = []
    existing = list_agenda(profile_id=profile_id)
    existing_keys = {x.get("slot_key") for x in existing if x.get("slot_key")}

    for day_offset in (0, 1):
        day = (now + timedelta(days=day_offset)).date()
        for hhmm in cfg.get("daily_times") or []:
            hour, minute = [int(v) for v in hhmm.split(":")]
            slot_dt = datetime(day.year, day.month, day.day, hour, minute)
            if slot_dt < now - timedelta(minutes=5):
                continue
            slot_key = f"{day.isoformat()}_{hhmm}"
            if slot_key in existing_keys:
                continue
            item = add_schedule_item(
                scheduled_at=slot_dt.strftime("%Y-%m-%dT%H:%M"),
                platforms=list(cfg.get("platforms") or ["youtube", "tiktok", "kwai"]),
                folder=None,
                topic=None,
                source="autopilot",
                slot_key=slot_key,
                profile_id=profile_id,
            )
            existing_keys.add(slot_key)
            created.append(item)

    return created


def _resolve_voice_for_item(
    item: dict[str, Any],
    cfg_pilot: dict[str, Any],
    default_voice: str,
    language: str = "pt-BR",
) -> str:
    """
    Para vídeos gerados pelo piloto automático (`source == "autopilot"`), alterna entre as vozes
    nativas do idioma do canal (ex.: Antonio/Francisca em PT-BR, Christopher/Ava em EN-US)
    caso o usuário não tenha travado uma única voz.
    """
    from src.profiles import get_rotation_voices

    rotation_voices = get_rotation_voices(language) or AUTOPILOT_VOICES
    configured_voice = str(cfg_pilot.get("voice") or "").strip()
    voice_locked = bool(cfg_pilot.get("voice_locked", False))

    if item.get("source") != "autopilot":
        if configured_voice and configured_voice.lower() != "auto":
            return configured_voice
        return default_voice

    # Se o usuário travou explicitamente uma voz (ou configurou uma voz customizada específica), respeita
    if voice_locked and configured_voice and configured_voice.lower() != "auto":
        return configured_voice
    if (
        configured_voice
        and configured_voice.lower() != "auto"
        and configured_voice != default_voice
        and configured_voice != "pt-BR-AntonioNeural"
    ):
        return configured_voice

    # Alterna automaticamente entre as vozes do idioma combinando dia + posição do horário agendado
    try:
        sched_dt = _parse_local_dt(str(item.get("scheduled_at") or ""))
        hhmm = sched_dt.strftime("%H:%M")
        daily_times = list(cfg_pilot.get("daily_times") or [])
        if hhmm in daily_times:
            slot_idx = daily_times.index(hhmm)
            parity = (sched_dt.toordinal() + slot_idx) % len(rotation_voices)
            return rotation_voices[parity]
        return rotation_voices[(sched_dt.toordinal() + sched_dt.hour) % len(rotation_voices)]
    except Exception:
        autopilot_count = sum(1 for it in list_agenda() if it.get("source") == "autopilot")
        return rotation_voices[autopilot_count % len(rotation_voices)]


def _ensure_video_for_item(
    item: dict[str, Any],
    on_log: Callable[[str], None] | None = None,
    on_progress: Callable[[int, str], None] | None = None,
    profile_id: str | None = None,
) -> dict[str, Any]:
    """Se o item agendado ainda não tem vídeo gerado, gera automaticamente uma história inédita para o perfil."""
    if item.get("folder"):
        return item

    pid = profile_id or item.get("profile_id")
    prof, out_dir, _ag_path, _ap_path, _cred_dir = _resolve_profile_ctx(pid)
    cfg_pilot = get_autopilot_config(profile_id=prof.id)
    app_cfg = AppConfig.from_env(ROOT_DIR / ".env")
    prof.apply_to_config(app_cfg)
    app_cfg.output_dir = out_dir
    app_cfg.music_dir = ROOT_DIR / "assets" / "music"
    app_cfg.visual_style = cfg_pilot.get("style") or app_cfg.visual_style
    app_cfg.tts_voice = _resolve_voice_for_item(item, cfg_pilot, app_cfg.tts_voice, language=prof.language)
    app_cfg.target_duration_seconds = int(cfg_pilot.get("duration") or app_cfg.target_duration_seconds)
    app_cfg.music_enabled = bool(cfg_pilot.get("music", True))

    start_msg = f"[{prof.name}] Gerando vídeo agendado ({item['scheduled_at'].replace('T', ' ')}) com voz {app_cfg.tts_voice}..."
    _update_item(
        item["id"],
        lambda it: it.update({"status": "generating", "progress_pct": 3, "progress_msg": start_msg}),
        profile_id=prof.id,
    )
    if on_progress:
        on_progress(3, f"[Agenda] {start_msg}")
    elif on_log:
        on_log(f"[Agenda] {start_msg}")

    def handle_progress(pct: int, msg: str) -> None:
        _update_item(
            item["id"],
            lambda it, p=pct, m=msg: it.update({"progress_pct": p, "progress_msg": m}),
            profile_id=prof.id,
        )
        if on_progress:
            on_progress(pct, f"[Agenda] {msg}")
        elif on_log:
            on_log(f"[Agenda {pct}%] {msg}")

    from src.pipeline import run_video_pipeline

    result = run_video_pipeline(
        topic=item.get("topic") or None,
        config=app_cfg,
        on_progress=handle_progress,
    )

    updated = _update_item(
        item["id"],
        lambda it: it.update(
            {
                "folder": result.project_dir.name,
                "topic": result.script.topic,
                "title": result.script.title,
                "description": result.script.description,
                "hashtags": result.script.hashtags,
                "bible_reference": result.script.bible_reference,
                "status": "scheduled",
                "progress_pct": 100,
                "progress_msg": "Vídeo gerado! Aguardando publicação...",
            }
        ),
        profile_id=prof.id,
    )
    return updated or item


def publish_schedule_item(
    item_id: str,
    force_now: bool = False,
    on_log: Callable[[str], None] | None = None,
    on_progress: Callable[[int, str], None] | None = None,
    on_state_change: Callable[[bool], None] | None = None,
    profile_id: str | None = None,
    only_platform: str | None = None,
) -> dict[str, Any]:
    """Executa a publicação (ou agendamento nativo no YouTube) de um item da fila do perfil."""
    prof, out_dir, _ag_path, _ap_path, cred_dir = _resolve_profile_ctx(profile_id)
    items = list_agenda(profile_id=prof.id)
    item = next((x for x in items if x.get("id") == item_id), None)
    if not item:
        raise ValueError(f"Agendamento '{item_id}' não encontrado.")

    if on_state_change:
        on_state_change(True)

    try:
        if not item.get("folder"):
            item = _ensure_video_for_item(item, on_log=on_log, on_progress=on_progress, profile_id=prof.id)

        video_path = out_dir / str(item["folder"]) / "video_final.mp4"
        if not video_path.exists():
            raise FileNotFoundError(f"Vídeo não encontrado: {video_path}")

        scheduled_dt = _parse_local_dt(item["scheduled_at"])
        now = _local_now()
        local_tz = datetime.now().astimezone().tzinfo
        publish_at_utc = None if force_now else scheduled_dt.replace(tzinfo=local_tz)

        _update_item(
            item_id,
            lambda it: it.update(
                {"status": "publishing", "progress_pct": 92, "progress_msg": "Enviando para plataformas..."}
            ),
            profile_id=prof.id,
        )
        if on_progress:
            on_progress(92, f"[Agenda] Enviando '{item.get('title')}' para as plataformas...")

        from src.publishers.kwai_packager import prepare_kwai_package
        from src.publishers.tiktok_publisher import upload_to_tiktok
        from src.publishers.youtube_publisher import upload_to_youtube

        results: dict[str, Any] = dict(item.get("results") or {})
        platforms = list(item.get("platforms") or [])
        title = str(item.get("title") or "História")
        description = str(item.get("description") or title)
        hashtags = list(item.get("hashtags") or prof.default_hashtags or ["#historias", "#shorts"])
        caption = f"{title}\n\n{description}\n\n{' '.join(hashtags)}".strip()

        target_plat = (only_platform or "").strip().lower() or None
        for plat in platforms:
            if target_plat and plat != target_plat:
                continue
            if (results.get(plat) or {}).get("ok"):
                continue
            try:
                if plat == "youtube":
                    msg = f"Enviando '{title}' para YouTube Shorts ({prof.name})..."
                    _update_item(item_id, lambda it, m=msg: it.update({"progress_msg": m}), profile_id=prof.id)
                    if on_progress:
                        on_progress(94, f"[Agenda] {msg}")
                    elif on_log:
                        on_log(f"[Agenda] {msg}")
                    from src.profiles import get_language_meta

                    yt_lang = get_language_meta(prof.language)["youtube_lang"]
                    res = upload_to_youtube(
                        video_path=video_path,
                        title=title,
                        description=description,
                        hashtags=hashtags,
                        publish_at_utc=publish_at_utc,
                        credentials_dir=cred_dir,
                        default_language=yt_lang,
                    )
                    results["youtube"] = res
                elif plat == "tiktok":
                    if not force_now and scheduled_dt > now + timedelta(seconds=30):
                        continue
                    msg = f"Enviando '{title}' para TikTok ({prof.name})..."
                    _update_item(item_id, lambda it, m=msg: it.update({"progress_msg": m}), profile_id=prof.id)
                    if on_progress:
                        on_progress(96, f"[Agenda] {msg}")
                    elif on_log:
                        on_log(f"[Agenda] {msg}")
                    res = upload_to_tiktok(video_path=video_path, caption=caption, credentials_dir=cred_dir)
                    results["tiktok"] = res
                elif plat == "kwai":
                    msg = "Preparando pacote 1-clique para Kwai..."
                    _update_item(item_id, lambda it, m=msg: it.update({"progress_msg": m}), profile_id=prof.id)
                    if on_progress:
                        on_progress(98, f"[Agenda] {msg}")
                    elif on_log:
                        on_log(f"[Agenda] {msg}")
                    res = prepare_kwai_package(
                        video_path=video_path,
                        title=title,
                        description=description,
                        hashtags=hashtags,
                    )
                    results["kwai"] = res
            except Exception as exc:
                results[plat] = {"ok": False, "error": str(exc)}
                if on_log:
                    on_log(f"[Agenda] Erro em {plat}: {exc}")

        done_ok = [p for p in platforms if (results.get(p) or {}).get("ok")]
        failed = [p for p in platforms if p in results and not (results.get(p) or {}).get("ok")]
        pending = [p for p in platforms if p not in results]

        if len(done_ok) == len(platforms):
            final_status = "published"
            final_msg = "Publicado com sucesso!"
        elif pending and not failed:
            final_status = "scheduled"
            final_msg = "Aguardando horário das plataformas restantes..."
        elif done_ok and failed:
            final_status = "partial"
            final_msg = "Publicação parcial (verifique detalhes por plataforma)"
        else:
            final_status = "failed"
            final_msg = "Falha na publicação (passe o mouse no erro)"

        updated = _update_item(
            item_id,
            lambda it: it.update(
                {
                    "results": results,
                    "status": final_status,
                    "progress_pct": 100 if final_status in ("published", "partial", "failed") else 95,
                    "progress_msg": final_msg,
                }
            ),
            profile_id=prof.id,
        )
        if on_progress:
            on_progress(100, f"[Agenda] {title}: {final_msg}")
        return updated or item
    finally:
        if on_state_change:
            on_state_change(False)


def mark_platform_done(
    item_id: str,
    platform: str,
    note: str = "Agendado manualmente",
    profile_id: str | None = None,
) -> dict[str, Any]:
    """Marca uma plataforma específica (ex.: tiktok agendado no TikTok Studio) como concluída na agenda."""
    plat = (platform or "").strip().lower()
    if plat not in VALID_PLATFORMS:
        raise ValueError(f"Plataforma inválida: {platform}")

    prof, _out_dir, _ag_path, _ap_path, _cred_dir = _resolve_profile_ctx(profile_id)

    def _apply(it: dict[str, Any]) -> None:
        results = dict(it.get("results") or {})
        results[plat] = {"ok": True, "manual": True, "note": note}
        platforms = list(it.get("platforms") or [])
        done_ok = [p for p in platforms if (results.get(p) or {}).get("ok")]
        failed = [p for p in platforms if p in results and not (results.get(p) or {}).get("ok")]
        pending = [p for p in platforms if p not in results]

        if platforms and len(done_ok) == len(platforms):
            final_status = "published"
            final_msg = "Publicado / agendado em todas as plataformas!"
        elif pending and not failed:
            final_status = "scheduled"
            final_msg = f"{plat.capitalize()} marcado como OK. Aguardando demais plataformas..."
        elif done_ok and failed:
            final_status = "partial"
            final_msg = "Publicação parcial (verifique detalhes por plataforma)"
        else:
            final_status = str(it.get("status") or "scheduled")
            final_msg = note

        it["results"] = results
        it["status"] = final_status
        it["progress_msg"] = final_msg

    updated = _update_item(item_id, _apply, profile_id=prof.id)
    if updated is None:
        raise ValueError(f"Agendamento '{item_id}' não encontrado.")
    return updated


def mark_folder_platform_done(
    folder: str,
    platform: str = "tiktok",
    note: str = "Agendado no TikTok Studio",
    profile_id: str | None = None,
) -> dict[str, Any]:
    """Marca uma pasta de vídeo pronto como concluída em uma plataforma (esteja ela na agenda ou avulsa)."""
    plat = (platform or "").strip().lower()
    if plat not in VALID_PLATFORMS:
        raise ValueError(f"Plataforma inválida: {platform}")

    clean_folder = (folder or "").strip()
    if not clean_folder:
        raise ValueError("Informe a pasta do vídeo.")

    prof, out_dir, ag_path, _ap_path, _cred_dir = _resolve_profile_ctx(profile_id)
    matching = [it for it in list_agenda(profile_id=prof.id) if it.get("folder") == clean_folder]
    if matching:
        last_updated = matching[0]
        for it in matching:
            last_updated = mark_platform_done(
                item_id=str(it["id"]),
                platform=plat,
                note=note,
                profile_id=prof.id,
            )
        return last_updated

    meta = _read_video_metadata(clean_folder, output_dir=out_dir)
    now_iso = _local_now().strftime("%Y-%m-%dT%H:%M")
    record: dict[str, Any] = {
        "id": uuid.uuid4().hex[:10],
        "profile_id": prof.id,
        "source": "manual_studio",
        "slot_key": None,
        "scheduled_at": now_iso,
        "platforms": [plat],
        "folder": clean_folder,
        "topic": meta["topic"],
        "title": meta["title"],
        "description": meta["description"],
        "hashtags": meta["hashtags"],
        "bible_reference": meta["bible_reference"],
        "status": "published",
        "progress_pct": 100,
        "progress_msg": note,
        "results": {plat: {"ok": True, "manual": True, "note": note}},
        "created_at": _local_now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    with _STATE_LOCK:
        items = _load_json(ag_path, [])
        if not isinstance(items, list):
            items = []
        items.append(record)
        _write_agenda(items, ag_path)
    return record


def clear_failed_empty_agenda(profile_id: str | None = None) -> int:
    """Remove itens antigos com status 'failed' sem vídeo gerado (folder vazio) para limpar a agenda."""
    _prof, _out_dir, ag_path, _ap_path, _cred_dir = _resolve_profile_ctx(profile_id)
    with _STATE_LOCK:
        items = _load_json(ag_path, [])
        if not isinstance(items, list):
            return 0
        kept = [it for it in items if not (it.get("status") == "failed" and not it.get("folder"))]
        removed = len(items) - len(kept)
        if removed > 0:
            _write_agenda(kept, ag_path)
        return removed


def list_pending_tiktok_videos(profile_id: str | None = None) -> list[dict[str, Any]]:
    """
    Lista TODOS os vídeos prontos (video_final.mp4) do perfil que ainda NÃO foram postados/agendados
    no TikTok — incluindo tanto os da agenda semanal quanto vídeos gerados avulsos!
    """
    prof, out_dir, _ag_path, _ap_path, _cred_dir = _resolve_profile_ctx(profile_id)
    if not out_dir.exists():
        return []

    agenda_items = list_agenda(profile_id=prof.id)
    by_folder: dict[str, list[dict[str, Any]]] = {}
    for it in agenda_items:
        f = str(it.get("folder") or "").strip()
        if f:
            by_folder.setdefault(f, []).append(it)

    scheduled_pending: list[dict[str, Any]] = []
    unscheduled_pending: list[dict[str, Any]] = []

    for folder_path in sorted(out_dir.iterdir(), key=lambda p: p.name, reverse=True):
        if not folder_path.is_dir():
            continue
        mp4 = folder_path / "video_final.mp4"
        if not mp4.is_file() or mp4.stat().st_size <= 0:
            continue

        fname = folder_path.name
        linked = by_folder.get(fname, [])

        # Se qualquer registro desse vídeo já marcou tiktok.ok == True, não está mais pendente
        if any(bool(((it.get("results") or {}).get("tiktok") or {}).get("ok")) for it in linked):
            continue

        try:
            meta = _read_video_metadata(fname, output_dir=out_dir)
        except Exception:
            continue

        # Escolhe o item principal da agenda (preferindo o que tem youtube ou scheduled_at)
        primary = next((it for it in linked if "tiktok" in (it.get("platforms") or [])), None) or (
            linked[0] if linked else None
        )
        yt_ok = any(bool(((it.get("results") or {}).get("youtube") or {}).get("ok")) for it in linked)
        tt_err = ""
        for it in linked:
            tt_res = (it.get("results") or {}).get("tiktok") or {}
            if tt_res.get("error"):
                tt_err = str(tt_res["error"])
                break

        hashtags = list(meta["hashtags"] or prof.default_hashtags or ["#shorts"])
        caption = f"{meta['title']}\n\n{meta['description']}\n\n{' '.join(hashtags)}".strip()

        entry = {
            "folder": fname,
            "title": meta["title"],
            "bible_reference": meta["bible_reference"],
            "caption": caption,
            "size_mb": round(mp4.stat().st_size / (1024 * 1024), 2),
            "in_agenda": primary is not None,
            "agenda_id": primary.get("id") if primary else None,
            "scheduled_at": primary.get("scheduled_at") if primary else "",
            "agenda_status": primary.get("status") if primary else "unscheduled",
            "youtube_ok": yt_ok,
            "tiktok_error": tt_err,
        }
        if entry["scheduled_at"]:
            scheduled_pending.append(entry)
        else:
            unscheduled_pending.append(entry)

    scheduled_pending.sort(key=lambda x: str(x["scheduled_at"]))
    return scheduled_pending + unscheduled_pending


class SchedulerEngine:
    """Thread leve em segundo plano que mantém o Piloto Automático rodando nos horários fixos."""

    def __init__(
        self,
        on_log: Callable[[str], None] | None = None,
        on_progress: Callable[[int, str], None] | None = None,
        on_state_change: Callable[[bool], None] | None = None,
        poll_seconds: int = 20,
    ) -> None:
        self.on_log = on_log
        self.on_progress = on_progress
        self.on_state_change = on_state_change
        self.poll_seconds = poll_seconds
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._busy_lock = threading.Lock()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, name="AutoVideoScheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    def _tick_profile(self, profile_id: str) -> None:
        prof, out_dir, _ag_path, _ap_path, cred_dir = _resolve_profile_ctx(profile_id)
        ensure_autopilot_slots(profile_id=prof.id)
        cfg = get_autopilot_config(profile_id=prof.id)
        lead = timedelta(minutes=int(cfg.get("lead_minutes") or 18))
        now = _local_now()

        for item in list_agenda(profile_id=prof.id):
            if item.get("status") != "scheduled":
                continue
            try:
                sched_dt = _parse_local_dt(item["scheduled_at"])
            except Exception:
                continue

            if not item.get("folder") and now >= (sched_dt - lead):
                if self.on_state_change:
                    self.on_state_change(True)
                try:
                    item = _ensure_video_for_item(
                        item, on_log=self.on_log, on_progress=self.on_progress, profile_id=prof.id
                    )
                except Exception as exc:
                    _update_item(
                        item["id"],
                        lambda it, e=str(exc): it.update(
                            {
                                "status": "failed",
                                "progress_pct": 0,
                                "progress_msg": f"Erro ao gerar vídeo: {e}",
                                "results": {"geracao": {"ok": False, "error": e}},
                            }
                        ),
                        profile_id=prof.id,
                    )
                    if self.on_log:
                        self.on_log(f"[Agenda:{prof.name}] Erro ao gerar vídeo: {exc}")
                    continue
                finally:
                    if self.on_state_change:
                        self.on_state_change(False)

            if not item.get("folder"):
                continue

            if item.get("source") == "batch_week":
                batch_video = out_dir / str(item["folder"]) / "video_final.mp4"
                if not batch_video.is_file() or batch_video.stat().st_size <= 0:
                    _update_item(
                        item["id"],
                        lambda it: it.update(
                            {
                                "progress_msg": "Lote semanal: aguardando imagens/render (rode --batch-week novamente)."
                            }
                        ),
                        profile_id=prof.id,
                    )
                    continue

            results = item.get("results") or {}
            plats = item.get("platforms") or []

            yt_pending = "youtube" in plats and "youtube" not in results
            if yt_pending and sched_dt > now + timedelta(minutes=3):
                from src.publishers.youtube_publisher import get_youtube_status

                if get_youtube_status(credentials_dir=cred_dir).get("connected"):
                    publish_schedule_item(
                        item["id"],
                        force_now=False,
                        on_log=self.on_log,
                        on_progress=self.on_progress,
                        on_state_change=self.on_state_change,
                        profile_id=prof.id,
                    )
                    continue

            if now >= sched_dt:
                publish_schedule_item(
                    item["id"],
                    force_now=False,
                    on_log=self.on_log,
                    on_progress=self.on_progress,
                    on_state_change=self.on_state_change,
                    profile_id=prof.id,
                )

    def tick_once(self) -> None:
        if not self._busy_lock.acquire(blocking=False):
            return
        try:
            from src.profiles import list_profiles

            for prof in list_profiles():
                try:
                    self._tick_profile(prof.id)
                except Exception as exc:
                    if self.on_log:
                        self.on_log(f"[Piloto:{prof.name}] Aviso: {exc}")
        finally:
            self._busy_lock.release()

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.tick_once()
            except Exception as exc:
                if self.on_log:
                    self.on_log(f"[Piloto] Aviso no ciclo: {exc}")
            self._stop_event.wait(self.poll_seconds)
