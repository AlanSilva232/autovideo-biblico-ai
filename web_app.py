from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from src.batch_generator import (
    BatchJobState,
    build_weekly_slots,
    run_weekly_batch,
    update_env_fooocus_settings,
)
from src.config import AppConfig
from src.music_generator import MUSIC_MOODS
from src.pipeline import run_video_pipeline
from src.profiles import (
    DEFAULT_PROFILE_ID,
    NICHE_HASHTAGS_BY_LANG,
    NICHE_TEMPLATES,
    SUPPORTED_LANGUAGES,
    create_profile,
    delete_profile,
    get_profile,
    list_profiles,
    update_profile,
)
from src.publishers.kwai_packager import KWAI_STUDIO_URL
from src.publishers.tiktok_publisher import (
    build_tiktok_auth_url,
    complete_tiktok_oauth,
    complete_tiktok_oauth_from_url,
    disconnect_tiktok,
    get_tiktok_status,
    verify_tiktok_connection,
)
from src.publishers.youtube_publisher import (
    authorize_youtube,
    disconnect_youtube,
    get_youtube_status,
    verify_youtube_connection,
)
from src.scheduler import (
    SchedulerEngine,
    add_schedule_item,
    clear_failed_empty_agenda,
    delete_schedule_item,
    ensure_autopilot_slots,
    get_autopilot_config,
    list_agenda,
    list_pending_tiktok_videos,
    mark_folder_platform_done,
    mark_platform_done,
    publish_schedule_item,
    save_autopilot_config,
)
from src.script_generator import remove_topic_from_history
from src.styles import VISUAL_STYLES
from src.video_adapter import (
    AdaptJobState,
    ensure_english_profile_from,
    list_adaptable_videos,
    run_adapt_batch,
)
from src.visual_generator import test_fooocus_connection
from src.visual_shots import clamp_shots_per_scene


ROOT_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = ROOT_DIR / "output"
INDEX_HTML_PATH = ROOT_DIR / "web" / "index.html"
HOST = "127.0.0.1"
PORT = 8765


class JobState:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.running = False
        self.percent = 0
        self.status_text = "Pronto para criar."
        self.logs: list[str] = []
        self.error: str | None = None
        self.last_video: dict[str, Any] | None = None

    def start(self, topic_label: str) -> bool:
        with self._lock:
            if self.running:
                return False
            self.running = True
            self.percent = 2
            self.status_text = f"Preparando: {topic_label}"
            self.logs = [f"[{time.strftime('%H:%M:%S')}] Iniciando geração..."]
            self.error = None
            self.last_video = None
            return True

    def progress(self, pct: int, msg: str) -> None:
        with self._lock:
            self.percent = pct
            self.status_text = msg
            self.logs.append(f"[{time.strftime('%H:%M:%S')}] {msg}")
            if len(self.logs) > 80:
                self.logs = self.logs[-80:]

    def set_external_running(self, active: bool) -> None:
        with self._lock:
            self.running = active
            if active:
                self.error = None
                if self.percent >= 100 or self.percent == 0:
                    self.percent = 3

    def log_only(self, msg: str) -> None:
        with self._lock:
            self.logs.append(f"[{time.strftime('%H:%M:%S')}] {msg}")
            if len(self.logs) > 80:
                self.logs = self.logs[-80:]

    def finish(self, video_info: dict[str, Any]) -> None:
        with self._lock:
            self.running = False
            self.percent = 100
            self.status_text = f"Pronto! {video_info['title']}"
            self.last_video = video_info

    def fail(self, err: str) -> None:
        with self._lock:
            self.running = False
            self.error = err
            self.status_text = "Erro na geração"
            self.logs.append(f"[{time.strftime('%H:%M:%S')}] ERRO: {err}")

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "running": self.running,
                "percent": self.percent,
                "status_text": self.status_text,
                "logs": list(self.logs),
                "error": self.error,
                "last_video": self.last_video,
            }


JOB = JobState()
BATCH_JOB = BatchJobState()
ADAPT_JOB = AdaptJobState()
SCHEDULER = SchedulerEngine(
    on_log=JOB.log_only,
    on_progress=JOB.progress,
    on_state_change=JOB.set_external_running,
    poll_seconds=20,
)


def _delete_video_folder(folder_name: str, profile_id: str | None = None) -> dict[str, Any]:
    clean_name = folder_name.strip()
    if not clean_name or "/" in clean_name or "\\" in clean_name or ".." in clean_name:
        raise ValueError("Nome de pasta inválido.")

    prof = get_profile(profile_id)
    out_root = prof.output_dir.resolve()
    target_dir = (out_root / clean_name).resolve()
    if target_dir.parent != out_root or not target_dir.exists() or not target_dir.is_dir():
        raise FileNotFoundError(f"Pasta de vídeo não encontrada: {clean_name}")

    topic: str | None = None
    script_json = target_dir / "script.json"
    if script_json.exists():
        try:
            data = json.loads(script_json.read_text(encoding="utf-8"))
            topic = data.get("topic") or data.get("title")
        except Exception:
            pass

    last_err: Exception | None = None
    for _ in range(4):
        try:
            shutil.rmtree(target_dir)
            last_err = None
            break
        except PermissionError as exc:
            last_err = exc
            time.sleep(0.35)
    if last_err is not None:
        raise RuntimeError(
            "O arquivo do vídeo está aberto em outro programa. Feche-o e tente novamente."
        ) from last_err

    removed_hist = remove_topic_from_history(
        history_path=prof.history_path,
        folder_name=clean_name,
        topic=topic,
    )
    return {"ok": True, "deleted_folder": clean_name, "history_removed": removed_hist}


def _list_recent_videos(profile_id: str | None = None) -> list[dict[str, Any]]:
    prof = get_profile(profile_id)
    out_dir = prof.output_dir
    if not out_dir.exists():
        return []
    videos: list[dict[str, Any]] = []
    for folder in sorted(out_dir.iterdir(), key=lambda p: p.name, reverse=True):
        if not folder.is_dir():
            continue
        mp4 = folder / "video_final.mp4"
        if not mp4.exists():
            continue
        title, ref, style, description = folder.name, "", "", ""
        hashtags: list[str] = []
        script_json = folder / "script.json"
        if script_json.exists():
            try:
                data = json.loads(script_json.read_text(encoding="utf-8"))
                title = data.get("title") or title
                ref = data.get("bible_reference") or ""
                style = data.get("style") or ""
                description = data.get("description") or ""
                hashtags = data.get("hashtags") or []
            except Exception:
                pass
        rel_url = f"/profile-output/{urllib.parse.quote(prof.id)}/{urllib.parse.quote(folder.name)}/video_final.mp4"
        kwai_caption = f"{title}\n\n{description}\n\n{' '.join(hashtags)} #kwai".strip()
        videos.append(
            {
                "profile_id": prof.id,
                "folder": folder.name,
                "title": title,
                "bible_reference": ref,
                "style": style,
                "kwai_caption": kwai_caption,
                "url": rel_url,
                "size_mb": round(mp4.stat().st_size / (1024 * 1024), 2),
                "abs_path": str(mp4.resolve()),
            }
        )
        if len(videos) >= 20:
            break
    return videos


def _run_generation_thread(params: dict[str, Any]) -> None:
    try:
        prof = get_profile(str(params.get("profile_id") or "").strip() or None)
        config = AppConfig.from_env(ROOT_DIR / ".env")
        prof.apply_to_config(config)
        config.music_dir = ROOT_DIR / "assets" / "music"

        style = str(params.get("style") or config.visual_style).strip().lower()
        if style in VISUAL_STYLES:
            config.visual_style = style

        voice = str(params.get("voice") or "").strip()
        if voice:
            config.tts_voice = voice

        mood = str(params.get("music_mood") or "").strip().lower()
        if mood in MUSIC_MOODS:
            config.music_mood = mood

        config.target_duration_seconds = max(35, min(110, int(params.get("duration") or config.target_duration_seconds)))
        config.music_enabled = bool(params.get("music", True))
        if params.get("visual_shots_per_scene") is not None:
            config.visual_shots_per_scene = clamp_shots_per_scene(
                params.get("visual_shots_per_scene"), default=config.visual_shots_per_scene
            )

        topic = str(params.get("topic") or "").strip() or None
        source_text = str(params.get("source_text") or "").strip() or None

        result = run_video_pipeline(
            topic=topic,
            config=config,
            on_progress=JOB.progress,
            source_text=source_text,
        )
        rel_url = (
            f"/profile-output/{urllib.parse.quote(prof.id)}/"
            f"{urllib.parse.quote(result.project_dir.name)}/video_final.mp4"
        )
        JOB.finish(
            {
                "profile_id": prof.id,
                "folder": result.project_dir.name,
                "title": result.script.title,
                "bible_reference": result.script.bible_reference,
                "hashtags": " ".join(result.script.hashtags),
                "duration": round(result.duration_seconds, 1),
                "url": rel_url,
                "abs_path": str(result.video_path.resolve()),
            }
        )
    except Exception as exc:
        JOB.fail(str(exc))


class StudioHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_json(self, data: Any, status: int = 200) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, html: str, status: int = 200) -> None:
        body = html.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _serve_video_file(self, file_path: Path) -> None:
        if not file_path.exists() or not file_path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        file_size = file_path.stat().st_size
        range_header = self.headers.get("Range")
        start, end, status = 0, file_size - 1, HTTPStatus.OK

        if range_header and range_header.startswith("bytes="):
            parts = range_header.replace("bytes=", "").split("-")
            if parts[0]:
                start = int(parts[0])
            if len(parts) > 1 and parts[1]:
                end = min(int(parts[1]), file_size - 1)
            status = HTTPStatus.PARTIAL_CONTENT

        length = max(0, end - start + 1)
        self.send_response(status)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if status == HTTPStatus.PARTIAL_CONTENT:
            self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
        self.end_headers()

        with open(file_path, "rb") as f:
            f.seek(start)
            remaining = length
            while remaining > 0:
                chunk = f.read(min(1024 * 256, remaining))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    break
                remaining -= len(chunk)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)
        profile_id = (qs.get("profile") or [DEFAULT_PROFILE_ID])[0].strip() or DEFAULT_PROFILE_ID

        if path in ("/", "/index.html"):
            self._send_html(INDEX_HTML_PATH.read_text(encoding="utf-8"))
            return

        if path == "/api/profiles":
            self._send_json(
                {
                    "profiles": [p.to_dict() for p in list_profiles()],
                    "templates": NICHE_TEMPLATES,
                    "music_moods": MUSIC_MOODS,
                    "languages": SUPPORTED_LANGUAGES,
                    "hashtags_by_lang": NICHE_HASHTAGS_BY_LANG,
                }
            )
            return

        if path == "/api/status":
            self._send_json(JOB.snapshot())
            return

        if path == "/api/videos":
            self._send_json(_list_recent_videos(profile_id=profile_id))
            return

        if path == "/api/accounts":
            prof = get_profile(profile_id)
            self._send_json(
                {
                    "profile_id": prof.id,
                    "profile_name": prof.name,
                    "youtube": get_youtube_status(credentials_dir=prof.credentials_dir),
                    "tiktok": get_tiktok_status(credentials_dir=prof.credentials_dir),
                    "kwai": {"studio_url": KWAI_STUDIO_URL},
                }
            )
            return

        if path == "/api/accounts/tiktok/auth-url":
            try:
                prof = get_profile(profile_id)
                self._send_json({"url": build_tiktok_auth_url(credentials_dir=prof.credentials_dir)})
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if path == "/oauth/tiktok/callback":
            code = (qs.get("code") or [""])[0]
            state = (qs.get("state") or [""])[0]
            err = (qs.get("error_description") or qs.get("error") or [""])[0]
            if err or not code:
                self._send_html(f"<h2>Erro ao conectar TikTok</h2><p>{err or 'Código não recebido.'}</p>", status=400)
                return
            try:
                prof = get_profile(profile_id)
                info = complete_tiktok_oauth(code, state, credentials_dir=prof.credentials_dir)
                self._send_html(
                    f"<body style='font-family:sans-serif;background:#12100e;color:#f5f1eb;padding:32px'>"
                    f"<h2 style='color:#ffd447'>TikTok conectado!</h2>"
                    f"<p>Conta: <strong>{info.get('display_name', 'TikTok')}</strong></p></body>"
                )
            except Exception as exc:
                self._send_html(f"<h2>Falha no login TikTok</h2><p>{exc}</p>", status=500)
            return

        if path == "/api/agenda":
            self._send_json(list_agenda(profile_id=profile_id))
            return

        if path == "/api/tiktok-pending":
            self._send_json(list_pending_tiktok_videos(profile_id=profile_id))
            return

        if path == "/api/autopilot":
            self._send_json(get_autopilot_config(profile_id=profile_id))
            return

        if path == "/api/fooocus":
            cfg = AppConfig.from_env(ROOT_DIR / ".env")
            self._send_json({"fooocus_api_url": cfg.fooocus_api_url, "fooocus_performance": cfg.fooocus_performance})
            return

        if path == "/api/batch/status":
            self._send_json(BATCH_JOB.snapshot())
            return

        if path == "/api/adapt/candidates":
            src_pid = (qs.get("source_profile") or [profile_id])[0].strip() or DEFAULT_PROFILE_ID
            tgt_pid = (qs.get("target_profile") or [""])[0].strip() or None
            try:
                self._send_json(list_adaptable_videos(src_pid, tgt_pid))
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if path == "/api/adapt/status":
            self._send_json(ADAPT_JOB.snapshot())
            return

        if path.startswith("/profile-output/"):
            rest = path[len("/profile-output/") :]
            parts = rest.split("/", 1)
            if len(parts) == 2:
                pid, rel = urllib.parse.unquote(parts[0]), urllib.parse.unquote(parts[1])
                out_root = get_profile(pid).output_dir.resolve()
                candidate = (out_root / rel).resolve()
                if str(candidate).startswith(str(out_root)) and candidate.suffix.lower() == ".mp4":
                    self._serve_video_file(candidate)
                    return
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        if path.startswith("/output/"):
            rel = urllib.parse.unquote(path[len("/output/") :])
            candidate = (OUTPUT_DIR / rel).resolve()
            if str(candidate).startswith(str(OUTPUT_DIR.resolve())) and candidate.suffix.lower() == ".mp4":
                self._serve_video_file(candidate)
                return
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8"))
        except Exception:
            payload = {}

        profile_id = str(payload.get("profile_id") or DEFAULT_PROFILE_ID).strip() or DEFAULT_PROFILE_ID

        if self.path == "/api/profiles/create":
            try:
                self._send_json(create_profile(payload).to_dict())
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if self.path == "/api/profiles/update":
            try:
                self._send_json(update_profile(str(payload.get("id") or profile_id).strip(), payload).to_dict())
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if self.path == "/api/profiles/delete":
            try:
                self._send_json({"ok": delete_profile(str(payload.get("id") or "").strip())})
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if self.path == "/api/generate":
            prof = get_profile(profile_id)
            has_source = bool(str(payload.get("source_text") or "").strip())
            label = payload.get("topic") or (f"Resumo ({prof.name})" if has_source else f"Nova história ({prof.name})")
            if not JOB.start(label):
                self._send_json({"error": "Já existe uma geração em andamento."}, status=409)
                return
            threading.Thread(target=_run_generation_thread, args=(payload,), daemon=True).start()
            self._send_json({"ok": True})
            return

        if self.path == "/api/open-folder":
            folder = str(payload.get("folder") or "").strip()
            out_root = get_profile(profile_id).output_dir.resolve()
            target = (out_root / folder / "video_final.mp4").resolve()
            if os.name == "nt" and target.exists() and str(target).startswith(str(out_root)):
                subprocess.Popen(["explorer", f"/select,{target}"])
            self._send_json({"ok": True})
            return

        if self.path == "/api/videos/delete":
            try:
                self._send_json(_delete_video_folder(str(payload.get("folder") or ""), profile_id=profile_id))
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if self.path == "/api/autopilot":
            cfg = save_autopilot_config(payload, profile_id=profile_id)
            if cfg.get("enabled"):
                ensure_autopilot_slots(profile_id=profile_id)
            self._send_json(cfg)
            return

        if self.path == "/api/agenda/add":
            try:
                item = add_schedule_item(
                    scheduled_at=str(payload.get("scheduled_at") or ""),
                    platforms=list(payload.get("platforms") or ["youtube", "tiktok", "kwai"]),
                    folder=payload.get("folder") or None,
                    topic=payload.get("topic") or None,
                    source="manual",
                    profile_id=profile_id,
                )
                self._send_json(item)
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if self.path == "/api/agenda/delete":
            self._send_json({"ok": delete_schedule_item(str(payload.get("id") or ""), profile_id=profile_id)})
            return

        if self.path == "/api/agenda/publish-now":
            threading.Thread(
                target=publish_schedule_item,
                kwargs={
                    "item_id": str(payload.get("id") or ""),
                    "force_now": True,
                    "on_log": JOB.log_only,
                    "on_progress": JOB.progress,
                    "on_state_change": JOB.set_external_running,
                    "profile_id": profile_id,
                },
                daemon=True,
            ).start()
            self._send_json({"ok": True})
            return

        if self.path == "/api/agenda/publish-platform":
            threading.Thread(
                target=publish_schedule_item,
                kwargs={
                    "item_id": str(payload.get("id") or ""),
                    "force_now": True,
                    "on_log": JOB.log_only,
                    "on_progress": JOB.progress,
                    "on_state_change": JOB.set_external_running,
                    "profile_id": profile_id,
                    "only_platform": str(payload.get("platform") or "").strip().lower(),
                },
                daemon=True,
            ).start()
            self._send_json({"ok": True})
            return

        if self.path == "/api/agenda/mark-platform-ok":
            try:
                self._send_json(
                    mark_platform_done(
                        item_id=str(payload.get("id") or ""),
                        platform=str(payload.get("platform") or ""),
                        note=str(payload.get("note") or "Agendado manualmente"),
                        profile_id=profile_id,
                    )
                )
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if self.path == "/api/agenda/mark-folder-ok":
            try:
                self._send_json(
                    mark_folder_platform_done(
                        folder=str(payload.get("folder") or ""),
                        platform=str(payload.get("platform") or "tiktok"),
                        note=str(payload.get("note") or "Agendado no TikTok Studio"),
                        profile_id=profile_id,
                    )
                )
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if self.path == "/api/agenda/clear-failed":
            self._send_json({"ok": True, "removed": clear_failed_empty_agenda(profile_id=profile_id)})
            return

        if self.path == "/api/accounts/youtube/connect":
            try:
                self._send_json(authorize_youtube(credentials_dir=get_profile(profile_id).credentials_dir))
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if self.path == "/api/accounts/youtube/disconnect":
            disconnect_youtube(credentials_dir=get_profile(profile_id).credentials_dir)
            self._send_json({"ok": True})
            return

        if self.path == "/api/accounts/tiktok/complete-url":
            try:
                info = complete_tiktok_oauth_from_url(
                    str(payload.get("url") or ""), credentials_dir=get_profile(profile_id).credentials_dir
                )
                self._send_json({"ok": True, "display_name": info.get("display_name", "Conta TikTok")})
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if self.path == "/api/accounts/tiktok/disconnect":
            disconnect_tiktok(credentials_dir=get_profile(profile_id).credentials_dir)
            self._send_json({"ok": True})
            return

        if self.path == "/api/accounts/test":
            prof = get_profile(profile_id)
            plat = str(payload.get("platform") or "all").strip().lower()
            out: dict[str, Any] = {"profile_id": prof.id, "profile_name": prof.name}
            if plat in ("all", "youtube"):
                out["youtube"] = verify_youtube_connection(credentials_dir=prof.credentials_dir)
            if plat in ("all", "tiktok"):
                out["tiktok"] = verify_tiktok_connection(credentials_dir=prof.credentials_dir)
            self._send_json(out)
            return

        if self.path == "/api/fooocus/save":
            try:
                self._send_json(
                    update_env_fooocus_settings(
                        ROOT_DIR / ".env",
                        str(payload.get("url") or ""),
                        str(payload.get("performance") or "Speed"),
                    )
                )
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if self.path == "/api/fooocus/test":
            try:
                self._send_json(test_fooocus_connection(str(payload.get("url") or "")))
            except Exception as exc:
                self._send_json({"ok": False, "message": f"Erro interno ao testar Fooocus: {exc}"}, status=200)
            return

        if self.path == "/api/batch/start":
            try:
                slots = build_weekly_slots(
                    start_date_str=payload.get("start_date"),
                    days=int(payload.get("days") or 7),
                    daily_times=payload.get("daily_times") or ["19:00"],
                )
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
                return
            if not BATCH_JOB.start(len(slots)):
                self._send_json({"error": "Já existe um lote semanal em andamento."}, status=409)
                return
            threading.Thread(
                target=run_weekly_batch,
                kwargs={
                    "params": payload,
                    "batch_state": BATCH_JOB,
                    "on_external_progress": JOB.progress,
                    "on_external_running": JOB.set_external_running,
                },
                daemon=True,
            ).start()
            self._send_json({"ok": True, "total_videos": len(slots)})
            return

        if self.path == "/api/batch/cancel":
            BATCH_JOB.request_cancel()
            self._send_json({"ok": True})
            return

        if self.path == "/api/adapt/create-en-profile":
            try:
                src_pid = str(payload.get("source_profile_id") or profile_id).strip() or DEFAULT_PROFILE_ID
                prof = ensure_english_profile_from(src_pid)
                self._send_json(prof.to_dict())
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if self.path == "/api/adapt/start":
            folders = [str(f).strip() for f in (payload.get("folders") or []) if str(f).strip()]
            if not folders:
                self._send_json({"error": "Selecione ao menos um vídeo para adaptar."}, status=400)
                return
            src_pid = str(payload.get("source_profile_id") or profile_id).strip() or DEFAULT_PROFILE_ID
            tgt_pid = str(payload.get("target_profile_id") or "").strip()
            if tgt_pid and tgt_pid == src_pid:
                self._send_json(
                    {"error": "Escolha um perfil de destino diferente do perfil de origem (ex.: um canal em Inglês)."},
                    status=400,
                )
                return
            if not ADAPT_JOB.start(len(folders)):
                self._send_json({"error": "Já existe uma adaptação de vídeos em andamento."}, status=409)
                return
            threading.Thread(
                target=run_adapt_batch,
                kwargs={
                    "params": payload,
                    "adapt_state": ADAPT_JOB,
                    "on_external_progress": JOB.progress,
                    "on_external_running": JOB.set_external_running,
                },
                daemon=True,
            ).start()
            self._send_json({"ok": True, "total_videos": len(folders)})
            return

        if self.path == "/api/adapt/cancel":
            ADAPT_JOB.request_cancel()
            self._send_json({"ok": True})
            return

        self.send_error(HTTPStatus.NOT_FOUND)


def main() -> None:
    url = f"http://{HOST}:{PORT}"
    SCHEDULER.start()
    server = ThreadingHTTPServer((HOST, PORT), StudioHandler)
    print(f"AutoVideo AI Studio rodando em {url}")
    print("Feche esta janela quando quiser encerrar o painel.")
    threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        SCHEDULER.stop()
        server.server_close()


if __name__ == "__main__":
    main()
