from __future__ import annotations

import json
import os
import re
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from src.config import AppConfig
from src.pipeline import _slugify, run_video_pipeline
from src.publishers.kwai_packager import prepare_kwai_package
from src.publishers.youtube_publisher import get_youtube_status
from src.scheduler import (
    AUTOPILOT_VOICES,
    OUTPUT_DIR,
    ROOT_DIR,
    VALID_PLATFORMS,
    delete_schedule_item,
    list_agenda,
    publish_schedule_item,
    upsert_batch_schedule_item,
)
from src.styles import VISUAL_STYLES
from src.visual_shots import clamp_shots_per_scene


ROTATION_STYLES = ("ilustracao", "realista", "3d", "pintura")


def update_env_fooocus_settings(
    env_path: Path,
    fooocus_url: str,
    performance: str = "Speed",
) -> dict[str, str]:
    """Salva FOOOCUS_API_URL e FOOOCUS_PERFORMANCE no .env sem perder outras chaves e atualiza os.environ."""
    clean_url = (fooocus_url or "").strip().rstrip("/")
    clean_perf = (performance or "Speed").strip()
    if clean_perf not in ("Speed", "Quality", "Extreme Speed"):
        clean_perf = "Speed"

    os.environ["FOOOCUS_API_URL"] = clean_url
    os.environ["FOOOCUS_PERFORMANCE"] = clean_perf

    lines: list[str] = []
    if env_path.exists():
        lines = env_path.read_text(encoding="utf-8").splitlines()

    def _upsert(entries: list[str], key: str, value: str) -> list[str]:
        prefix = f"{key}="
        replaced = False
        out: list[str] = []
        for line in entries:
            if line.strip().startswith(prefix):
                out.append(f"{key}={value}")
                replaced = True
            else:
                out.append(line)
        if not replaced:
            out.append(f"{key}={value}")
        return out

    lines = _upsert(lines, "FOOOCUS_API_URL", clean_url)
    lines = _upsert(lines, "FOOOCUS_PERFORMANCE", clean_perf)
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"fooocus_api_url": clean_url, "fooocus_performance": clean_perf}


def build_weekly_slots(
    start_date_str: str | None,
    days: int,
    daily_times: list[str] | str,
) -> list[datetime]:
    """Gera a lista ordenada de datas/horários futuros para o lote semanal."""
    if isinstance(daily_times, str):
        parsed_times = [t.strip() for t in daily_times.split(",") if t.strip()]
    else:
        parsed_times = [str(t).strip() for t in daily_times if str(t).strip()]

    valid_times = sorted(
        {t for t in parsed_times if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t)}
    )
    if not valid_times:
        raise ValueError("Informe ao menos um horário válido no formato HH:MM (ex: 19:00 ou 12:00, 19:00).")

    days_clamped = max(1, min(14, int(days)))
    now = datetime.now()
    if start_date_str and start_date_str.strip():
        base_day = date.fromisoformat(start_date_str.strip()[:10])
    else:
        base_day = (now + timedelta(days=1)).date()

    slots: list[datetime] = []
    for offset in range(days_clamped):
        d = base_day + timedelta(days=offset)
        for hhmm in valid_times:
            hh, mm = [int(v) for v in hhmm.split(":")]
            slot_dt = datetime(d.year, d.month, d.day, hh, mm)
            # Evita criar slots no passado caso o usuário comece hoje
            if slot_dt <= now + timedelta(minutes=2):
                continue
            slots.append(slot_dt)

    if not slots:
        raise ValueError("Todos os horários escolhidos já passaram. Escolha uma data a partir de amanhã ou horário futuro.")
    return slots


class BatchJobState:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.running = False
        self.cancel_requested = False
        self.total_videos = 0
        self.current_index = 0
        self.current_video_pct = 0
        self.overall_pct = 0
        self.status_text = "Pronto para gerar um lote semanal de vídeos."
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
            self.current_video_pct = 0
            self.overall_pct = 1
            self.status_text = f"Iniciando lote de {total} vídeos..."
            self.logs = [f"[{time.strftime('%H:%M:%S')}] Lote semanal iniciado ({total} vídeos)."]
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
            self.current_video_pct = max(0, min(100, video_pct))
            done_before = max(0, video_idx - 1)
            total = max(1, self.total_videos)
            self.overall_pct = min(99, int(((done_before + self.current_video_pct / 100.0) / total) * 100))
            self.status_text = f"Vídeo {video_idx}/{total} ({self.current_video_pct}%): {msg}"
            self.logs.append(f"[{time.strftime('%H:%M:%S')}] [V{video_idx}/{total}] {msg}")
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
                "current_video_pct": self.current_video_pct,
                "overall_pct": self.overall_pct,
                "status_text": self.status_text,
                "logs": list(self.logs),
                "completed": list(self.completed),
                "failed": list(self.failed),
            }


def _find_or_build_batch_dir(output_dir: Path, slot_prefix: str) -> Path:
    """Reaproveita pasta já existente do mesmo slot (com ou sem título) para manter a retomada 100% intacta."""
    if output_dir.exists():
        for cand in sorted(output_dir.iterdir()):
            if cand.is_dir() and (cand.name == slot_prefix or cand.name.startswith(f"{slot_prefix}_")):
                return cand
    return output_dir / slot_prefix


def _attach_title_to_batch_dir(result: Any, slot_prefix: str, history_path: Path) -> None:
    """Renomeia `lote_YYYYMMDD_HHMM` para `lote_YYYYMMDD_HHMM_<titulo>` após concluir o vídeo."""
    cur_dir: Path = result.project_dir
    title = (result.script.title or result.script.topic or "").strip()
    if not title or cur_dir.name != slot_prefix:
        return
    slug = _slugify(title, max_len=44)
    if not slug:
        return
    target_dir = cur_dir.parent / f"{slot_prefix}_{slug}"
    if target_dir.exists():
        return
    try:
        cur_dir.rename(target_dir)
    except OSError:
        return

    old_str = str(cur_dir.resolve())
    new_str = str(target_dir.resolve())
    result.project_dir = target_dir
    result.video_path = target_dir / result.video_path.name
    result.srt_path = target_dir / result.srt_path.name
    result.script_json_path = target_dir / result.script_json_path.name

    # Atualiza caminho no historico.json se já gravado
    if history_path.is_file():
        try:
            hist = json.loads(history_path.read_text(encoding="utf-8"))
            if isinstance(hist, list):
                changed = False
                for item in hist:
                    if isinstance(item, dict) and old_str in str(item.get("video_path", "")):
                        item["video_path"] = str(item["video_path"]).replace(old_str, new_str)
                        changed = True
                if changed:
                    history_path.write_text(json.dumps(hist, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass


def _clear_empty_slot_collision(slot_key: str, profile_id: str | None = None) -> None:
    """Se já existir um slot vazio do piloto automático no mesmo horário, substitui pelo vídeo pronto do lote."""
    for item in list_agenda(profile_id=profile_id):
        if item.get("slot_key") == slot_key and not item.get("folder") and item.get("status") == "scheduled":
            delete_schedule_item(str(item["id"]), profile_id=profile_id)


def run_weekly_batch(
    params: dict[str, Any],
    batch_state: BatchJobState,
    on_external_progress: Callable[[int, str], None] | None = None,
    on_external_running: Callable[[bool], None] | None = None,
) -> None:
    """Gera uma semana inteira de vídeos em sequência (usando Fooocus Colab) para o perfil escolhido e agenda tudo."""
    if on_external_running:
        on_external_running(True)

    try:
        from src.profiles import get_profile, get_rotation_voices

        profile = get_profile(str(params.get("profile_id") or "").strip() or None)
        profile.ensure_dirs()
        rotation_voices = get_rotation_voices(profile.language) or AUTOPILOT_VOICES

        slots = build_weekly_slots(
            start_date_str=params.get("start_date"),
            days=int(params.get("days") or 7),
            daily_times=params.get("daily_times") or ["19:00"],
        )
        platforms = [p for p in (params.get("platforms") or ["youtube", "tiktok", "kwai"]) if p in VALID_PLATFORMS]
        if not platforms:
            platforms = ["youtube"]

        style_choice = str(params.get("style") or profile.default_style or "3d").strip().lower()
        duration = max(45, min(110, int(params.get("duration") or 72)))
        music_enabled = bool(params.get("music", True))
        shots_per_scene = clamp_shots_per_scene(params.get("visual_shots_per_scene"), default=2)
        schedule_yt_now = bool(params.get("schedule_youtube_now", True))
        fooocus_url = str(params.get("fooocus_url") or "").strip().rstrip("/")
        fooocus_perf = str(params.get("fooocus_performance") or "Speed").strip()
        offline_mode = bool(params.get("offline", False))

        yt_connected = (
            get_youtube_status(credentials_dir=profile.credentials_dir).get("connected", False)
            if ("youtube" in platforms and schedule_yt_now)
            else False
        )
        reserved_topics: list[str] = []

        for idx, slot_dt in enumerate(slots, start=1):
            if batch_state.is_cancel_requested():
                batch_state.log("Lote interrompido pelo usuário.")
                break

            slot_iso = slot_dt.strftime("%Y-%m-%dT%H:%M")
            slot_key = slot_dt.strftime("%Y-%m-%d_%H:%M")
            slot_prefix = f"lote_{slot_dt.strftime('%Y%m%d_%H%M')}"
            project_dir = _find_or_build_batch_dir(profile.output_dir, slot_prefix)

            # Configura cada vídeo herdando o perfil ativo (nicho, trilha, marca, cores) + voz alternada
            app_cfg = AppConfig.from_env(ROOT_DIR / ".env")
            profile.apply_to_config(app_cfg)
            app_cfg.music_dir = ROOT_DIR / "assets" / "music"
            app_cfg.target_duration_seconds = duration
            app_cfg.music_enabled = music_enabled
            app_cfg.visual_shots_per_scene = shots_per_scene
            app_cfg.tts_voice = rotation_voices[(idx - 1) % len(rotation_voices)]

            if style_choice == "alternar":
                app_cfg.visual_style = ROTATION_STYLES[(idx - 1) % len(ROTATION_STYLES)]
            elif style_choice in VISUAL_STYLES:
                app_cfg.visual_style = style_choice

            if fooocus_url:
                app_cfg.fooocus_api_url = fooocus_url
                app_cfg.fooocus_performance = fooocus_perf
                if "fooocus" not in app_cfg.visual_provider_order:
                    app_cfg.visual_provider_order = ["fooocus", *app_cfg.visual_provider_order]

            batch_state.update_step(
                idx,
                2,
                f"[{profile.name}] Iniciando vídeo para {slot_iso.replace('T', ' ')} (voz: {app_cfg.tts_voice}, estilo: {app_cfg.visual_style}, {6 * shots_per_scene} imgs)...",
            )

            def _on_prog(pct: int, msg: str, v_idx: int = idx) -> None:
                batch_state.update_step(v_idx, pct, msg)
                if on_external_progress:
                    on_external_progress(pct, f"[Lote {v_idx}/{len(slots)}] {msg}")

            try:
                result = run_video_pipeline(
                    topic=None,
                    config=app_cfg,
                    offline=offline_mode,
                    on_progress=_on_prog,
                    project_dir=project_dir,
                    excluded_topics=reserved_topics,
                )
                if result.script.topic and result.script.topic not in reserved_topics:
                    reserved_topics.append(result.script.topic)

                _attach_title_to_batch_dir(result, slot_prefix, profile.history_path)

                _clear_empty_slot_collision(slot_key, profile_id=profile.id)
                agenda_item, _action = upsert_batch_schedule_item(
                    scheduled_at=slot_iso,
                    platforms=platforms,
                    folder=result.project_dir.name,
                    slot_key=slot_key,
                    topic=result.script.topic,
                    title=result.script.title,
                    description=result.script.description,
                    hashtags=result.script.hashtags,
                    bible_reference=result.script.bible_reference,
                    source="batch",
                    profile_id=profile.id,
                )

                yt_scheduled = False
                if yt_connected and not offline_mode:
                    batch_state.update_step(idx, 98, f"Enviando '{result.script.title}' agendado para o YouTube ({slot_iso})...")
                    try:
                        updated = publish_schedule_item(
                            agenda_item["id"],
                            force_now=False,
                            on_log=batch_state.log,
                            profile_id=profile.id,
                        )
                        yt_scheduled = bool(((updated.get("results") or {}).get("youtube") or {}).get("ok"))
                    except Exception as yt_exc:
                        batch_state.log(f"Aviso ao agendar YouTube nativamente: {yt_exc}")

                if "kwai" in platforms:
                    try:
                        prepare_kwai_package(
                            video_path=result.video_path,
                            title=result.script.title,
                            description=result.script.description,
                            hashtags=result.script.hashtags,
                        )
                    except Exception:
                        pass

                batch_state.record_success(
                    {
                        "index": idx,
                        "scheduled_at": slot_iso,
                        "title": result.script.title,
                        "bible_reference": result.script.bible_reference,
                        "folder": result.project_dir.name,
                        "voice": app_cfg.tts_voice,
                        "style": app_cfg.visual_style,
                        "duration": round(result.duration_seconds, 1),
                        "youtube_scheduled": yt_scheduled,
                    }
                )
                batch_state.update_step(
                    idx,
                    100,
                    f"Concluído e agendado para {slot_iso.replace('T', ' ')}: {result.script.title}"
                    + (" (já agendado no YouTube!)" if yt_scheduled else ""),
                )
            except Exception as exc:
                batch_state.record_failure(
                    {
                        "index": idx,
                        "scheduled_at": slot_iso,
                        "error": str(exc),
                    }
                )
                batch_state.log(f"ERRO no vídeo {idx}/{len(slots)} ({slot_iso}): {exc}")

        snap = batch_state.snapshot()
        ok_count = len(snap["completed"])
        fail_count = len(snap["failed"])
        summary = f"Lote finalizado! {ok_count}/{len(slots)} vídeos gerados e agendados" + (
            f" ({fail_count} com erro)." if fail_count else " com sucesso!"
        )
        batch_state.finish(summary)
    except Exception as exc:
        batch_state.finish(f"Erro ao iniciar lote semanal: {exc}")
    finally:
        if on_external_running:
            on_external_running(False)
