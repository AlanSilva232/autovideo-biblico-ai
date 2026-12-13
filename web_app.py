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
    NICHE_TEMPLATES,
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
)
from src.publishers.youtube_publisher import (
    authorize_youtube,
    disconnect_youtube,
    get_youtube_status,
)
from src.scheduler import (
    SchedulerEngine,
    add_schedule_item,
    delete_schedule_item,
    ensure_autopilot_slots,
    get_autopilot_config,
    list_agenda,
    mark_platform_done,
    publish_schedule_item,
    save_autopilot_config,
)
from src.script_generator import remove_topic_from_history
from src.styles import VISUAL_STYLES
from src.visual_generator import test_fooocus_connection


ROOT_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = ROOT_DIR / "output"
HOST = "127.0.0.1"
PORT = 8765


class JobState:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.running = False
        self.percent = 0
        self.status_text = "Pronto para gerar um novo vídeo bíblico."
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
SCHEDULER = SchedulerEngine(
    on_log=JOB.log_only,
    on_progress=JOB.progress,
    on_state_change=JOB.set_external_running,
    poll_seconds=20,
)


def _delete_video_folder(folder_name: str, profile_id: str | None = None) -> dict[str, Any]:
    """Apaga a pasta do vídeo gerado do perfil e remove o registro correspondente do historico.json."""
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
            "O arquivo do vídeo está aberto em outro programa (ex.: reprodutor do Windows). Feche-o e tente novamente."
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
        title = folder.name
        ref = ""
        style = ""
        description = ""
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

        duration = int(params.get("duration") or config.target_duration_seconds)
        config.target_duration_seconds = max(35, min(110, duration))

        config.music_enabled = bool(params.get("music", True))
        if params.get("visual_shots_per_scene") is not None:
            from src.visual_shots import clamp_shots_per_scene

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


HTML_PAGE = """<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>AutoVideo Bíblico AI — Estúdio & Piloto Automático</title>
<style>
  :root {
    --bg: #0c0a09; --card: #171412; --border: #2c251f;
    --gold: #ffd447; --text: #f5f1eb; --muted: #a89f94;
    --ok: #4ade80; --warn: #fbbf24; --err: #f87171;
  }
  * { box-sizing: border-box; font-family: "Segoe UI", system-ui, -apple-system, sans-serif; }
  body {
    margin: 0; background: radial-gradient(circle at top, #1f1912 0%, var(--bg) 55%);
    color: var(--text); min-height: 100vh; padding: 20px 16px 48px;
  }
  .container { max-width: 1040px; margin: 0 auto; }
  header { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px; margin-bottom: 16px; }
  h1 { margin: 0; font-size: 24px; color: var(--gold); }
  .sub { color: var(--muted); font-size: 13px; margin-top: 3px; }
  .tabs { display: flex; gap: 8px; flex-wrap: wrap; }
  .tab-btn {
    padding: 10px 16px; border-radius: 10px; border: 1px solid var(--border);
    background: #14110f; color: var(--muted); font-size: 13.5px; font-weight: 700; cursor: pointer;
  }
  .tab-btn.active { border-color: var(--gold); background: #261e10; color: var(--gold); }
  .tab-pane { display: none; }
  .tab-pane.active { display: block; }
  .grid-2 { display: grid; grid-template-columns: 1.15fr 0.85fr; gap: 18px; }
  .grid-eq { display: grid; grid-template-columns: 1fr 1fr; gap: 18px; }
  .grid-3 { display: grid; grid-template-columns: repeat(3, 1fr); gap: 16px; }
  @media (max-width: 840px) { .grid-2, .grid-eq, .grid-3 { grid-template-columns: 1fr; } }
  .card {
    background: var(--card); border: 1px solid var(--border); border-radius: 16px;
    padding: 20px; box-shadow: 0 12px 32px rgba(0,0,0,0.45);
  }
  .card h2 { margin: 0 0 12px; font-size: 16px; color: var(--gold); }
  label { display: block; font-size: 12.5px; color: var(--muted); margin: 12px 0 5px; font-weight: 600; }
  label:first-child { margin-top: 0; }
  input[type=text], input[type=datetime-local], input[type=number], input[type=color], select, textarea {
    width: 100%; background: #100e0c; color: var(--text); border: 1px solid #352d25;
    border-radius: 10px; padding: 10px 12px; font-size: 13.5px; outline: none; font-family: inherit;
  }
  textarea { resize: vertical; line-height: 1.45; }
  input:focus, select:focus, textarea:focus { border-color: var(--gold); }
  .profile-bar {
    display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap;
    background: #14110f; border: 1px solid #352c22; border-radius: 14px; padding: 10px 14px; margin-bottom: 16px;
  }
  .profile-bar-left { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; flex: 1; }
  .tpl-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 8px; margin-bottom: 12px; }
  .tpl-btn {
    background: #100e0c; border: 1px solid #352d25; border-radius: 10px; padding: 10px; text-align: left;
    color: var(--text); cursor: pointer; font-size: 12.5px;
  }
  .tpl-btn:hover { border-color: var(--gold); background: #211b10; }
  .styles { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
  .style-btn {
    background: #110f0d; border: 1px solid #322a22; color: var(--text); border-radius: 10px;
    padding: 9px 11px; cursor: pointer; text-align: left;
  }
  .style-btn strong { display: block; font-size: 13px; }
  .style-btn span { font-size: 11px; color: var(--muted); }
  .style-btn.active { border-color: var(--gold); background: #231c10; box-shadow: 0 0 0 1px var(--gold); }
  .row { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
  .check { display: inline-flex; align-items: center; gap: 8px; margin: 10px 14px 0 0; cursor: pointer; font-size: 13.5px; }
  .check input { width: 17px; height: 17px; accent-color: var(--gold); }
  .cta {
    width: 100%; margin-top: 16px; padding: 14px 18px; border: none; border-radius: 12px;
    background: linear-gradient(135deg, #ffe066, #e0a819); color: #161108;
    font-size: 15px; font-weight: 800; cursor: pointer;
  }
  .cta:disabled { opacity: 0.55; cursor: not-allowed; }
  .btn-sec {
    padding: 8px 12px; border-radius: 9px; border: 1px solid #3c3227;
    background: #1f1a14; color: var(--text); font-size: 12.5px; cursor: pointer;
  }
  .btn-sec:hover { border-color: var(--gold); color: var(--gold); }
  .btn-danger { border-color: #5c2424; color: #fca5a5; }
  .bar-bg { height: 10px; background: #26201a; border-radius: 99px; overflow: hidden; margin-top: 14px; }
  .bar-fill { height: 100%; width: 0%; background: linear-gradient(90deg, #e0a819, #ffe580); transition: width 0.35s; }
  .status { margin-top: 9px; font-size: 13px; color: var(--gold); font-weight: 600; min-height: 18px; }
  .logs {
    margin-top: 10px; background: #0d0b09; border: 1px solid #26201a; border-radius: 10px;
    padding: 10px; font-family: Consolas, monospace; font-size: 11.5px; color: #c7bfb4;
    height: 145px; overflow-y: auto; white-space: pre-wrap;
  }
  .err { margin-top: 10px; padding: 10px; border-radius: 10px; background: #331414; color: #ffb3b3; font-size: 13px; display: none; }
  .preview-box { display: flex; flex-direction: column; align-items: center; }
  video {
    width: 100%; max-width: 265px; aspect-ratio: 9/16; background: #050505;
    border-radius: 14px; border: 1px solid #352c22; object-fit: cover;
  }
  .list-item {
    display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap;
    padding: 10px 12px; border-radius: 10px; background: #110f0d; border: 1px solid #25201a; margin-bottom: 8px;
  }
  .badge {
    display: inline-block; padding: 3px 8px; border-radius: 99px; font-size: 11px; font-weight: 700;
    background: #27211a; color: var(--muted); margin-right: 4px;
  }
  .b-ok { background: #12331f; color: var(--ok); }
  .b-warn { background: #33270d; color: var(--warn); }
  .b-err { background: #381515; color: var(--err); }
  .pill-toggle {
    display: flex; align-items: center; justify-content: space-between; gap: 12px;
    padding: 12px 14px; border-radius: 12px; background: #110f0d; border: 1px solid #332a1f; margin-bottom: 12px;
  }
</style>
</head>
<body>
<div class="container">
  <header>
    <div>
      <h1>AutoVideo AI Studio</h1>
      <div class="sub">Multi-Nicho · Perfis Isolados · Fooocus 12 Imagens · Piloto Automático (YouTube · TikTok · Kwai)</div>
    </div>
    <div class="tabs">
      <button class="tab-btn active" data-tab="criar" onclick="openTab('criar', this)">🎬 Criar Vídeo</button>
      <button class="tab-btn" data-tab="lote" onclick="openTab('lote', this)">📦 Lote Semanal</button>
      <button class="tab-btn" data-tab="agenda" onclick="openTab('agenda', this)">📅 Agenda & Piloto</button>
      <button class="tab-btn" data-tab="contas" onclick="openTab('contas', this)">🔗 Contas</button>
      <button class="tab-btn" data-tab="perfis" onclick="openTab('perfis', this)">🎭 Perfis & Nichos</button>
    </div>
  </header>

  <div class="profile-bar">
    <div class="profile-bar-left">
      <span style="font-size:12px;color:var(--muted);font-weight:700;text-transform:uppercase;">Canal / Perfil ativo:</span>
      <select id="activeProfileSelect" onchange="switchProfile(this.value)" style="width:auto;min-width:250px;padding:8px 12px;font-weight:700;color:var(--gold);"></select>
      <span id="activeProfileSummary" style="font-size:12px;color:var(--muted);"></span>
    </div>
    <div style="display:flex;gap:8px;">
      <button class="btn-sec" onclick="openNewProfileForm()">➕ Novo Perfil / Nicho</button>
    </div>
  </div>

  <!-- ABA 1: CRIAR VÍDEO -->
  <div id="tab-criar" class="tab-pane active">
    <div class="grid-2">
      <div class="card">
        <label for="topic" id="topicLabel">Tema ou história (deixe vazio para sortear uma inédita do nicho)</label>
        <input id="topic" type="text" placeholder="Ex: Um hotel abandonado onde o elevador para às 3h14 (ou deixe em branco)" />

        <label for="sourceText">📝 Resumir história / texto livre (opcional — cole qualquer conto, notícia, resumo de livro/filme ou roteiro base)</label>
        <textarea id="sourceText" rows="3" placeholder="Opcional: cole aqui uma história longa ou resumo para a IA adaptar em 6 cenas cinematográficas no tom deste perfil..."></textarea>

        <label>Estilo visual</label>
        <div class="styles" id="styles">
          <button type="button" class="style-btn active" data-style="3d">
            <strong>3D Pixar / Disney</strong><span>Animação 3D cinematográfica</span>
          </button>
          <button type="button" class="style-btn" data-style="3d_sombrio">
            <strong>3D Sombrio</strong><span>Coraline / Tim Burton Dark</span>
          </button>
          <button type="button" class="style-btn" data-style="terror_gotico">
            <strong>Terror Gótico</strong><span>Dark Fantasy & névoa</span>
          </button>
          <button type="button" class="style-btn" data-style="noir">
            <strong>Cinema Noir</strong><span>Mistério & thriller sombrio</span>
          </button>
          <button type="button" class="style-btn" data-style="ilustracao">
            <strong>Ilustração Pintada</strong><span>Estilo storybook dourado</span>
          </button>
          <button type="button" class="style-btn" data-style="realista">
            <strong>Cinema Realista</strong><span>Filme épico 65mm</span>
          </button>
          <button type="button" class="style-btn" data-style="pintura">
            <strong>Pintura Épica</strong><span>Óleo clássico dramático</span>
          </button>
        </div>

        <div class="row">
          <div>
            <label for="voice">Voz da narração</label>
            <select id="voice">
              <option value="pt-BR-AntonioNeural">Antônio (Masculina Grave/Solene)</option>
              <option value="pt-BR-FranciscaNeural">Francisca (Feminina Emotiva)</option>
              <option value="pt-BR-ThalitaMultilingualNeural">Thalita (Feminina Moderna)</option>
            </select>
          </div>
          <div>
            <label for="duration">Duração aproximada</label>
            <select id="duration">
              <option value="72" selected>Ideal (~65 a 80s — 6 cenas)</option>
              <option value="55">Médio (~50 a 60s)</option>
              <option value="88">Longo (~80 a 95s)</option>
            </select>
          </div>
        </div>

        <div class="row">
          <div>
            <label for="shotsPerScene">Ritmo visual (imagens)</label>
            <select id="shotsPerScene">
              <option value="2" selected>12 imagens (2 por cena — Cinema)</option>
              <option value="1">6 imagens (1 por cena — 2x mais rápido)</option>
            </select>
          </div>
          <div>
            <label for="musicMood">Clima da trilha sonora</label>
            <select id="musicMood">
              <option value="celestial">Celestial / Emotivo</option>
              <option value="terror">Terror / Sombrio Profundo</option>
              <option value="tensao">Suspense / Mistério</option>
              <option value="calmo">Calmo / Autoajuda</option>
              <option value="epico">Épico Cinematográfico</option>
            </select>
          </div>
        </div>

        <label class="check">
          <input id="music" type="checkbox" checked />
          <span>Incluir trilha sonora instrumental de fundo</span>
        </label>

        <button id="goBtn" class="cta" onclick="startGeneration()">🎬 GERAR VÍDEO AGORA</button>
        <div class="bar-bg"><div class="bar-fill" id="bar"></div></div>
        <div class="status" id="status">Pronto para gerar um novo vídeo.</div>
        <div class="err" id="errBox"></div>
        <div class="logs" id="logs">Aguardando comando...</div>
      </div>

      <div class="card preview-box">
        <video id="player" controls playsinline></video>
        <div id="videoMeta" style="margin-top:10px;text-align:center;font-size:13px;color:var(--muted);">
          O vídeo pronto aparecerá aqui
        </div>
        <div id="videoActions" style="display:none;gap:8px;margin-top:10px;flex-wrap:wrap;justify-content:center;">
          <button class="btn-sec" onclick="openCurrentFolder()">📂 Abrir pasta</button>
          <button class="btn-sec" onclick="quickScheduleCurrent()">📅 Agendar este vídeo</button>
          <button class="btn-sec" onclick="copyCaptionCurrent()">📋 Copiar legenda</button>
          <button class="btn-sec" onclick="openTikTokStudioCurrent()">🌐 TikTok Studio</button>
          <button class="btn-sec" onclick="copyKwaiCurrent()">🧡 Kwai</button>
        </div>
        <div style="width:100%;margin-top:16px;">
          <div style="font-size:12px;color:var(--muted);margin-bottom:8px;text-transform:uppercase;">Vídeos gerados</div>
          <div id="historyList"></div>
        </div>
      </div>
    </div>
  </div>

  <!-- ABA 2: AGENDA & PILOTO AUTOMÁTICO -->
  <div id="tab-agenda" class="tab-pane">
    <div class="grid-eq" style="margin-bottom:18px;">
      <div class="card">
        <h2>🤖 Piloto Automático Diário</h2>
        <div class="pill-toggle">
          <div>
            <strong id="pilotLabel">Piloto Automático: DESLIGADO</strong>
            <div style="font-size:12px;color:var(--muted);">Gera história inédita e publica/agenda nos horários fixos</div>
          </div>
          <input id="pilotEnabled" type="checkbox" style="width:22px;height:22px;accent-color:var(--gold);cursor:pointer;" />
        </div>

        <label for="pilotTimes">Horários diários fixos (separados por vírgula, formato 24h)</label>
        <input id="pilotTimes" type="text" value="12:00, 19:00" placeholder="Ex: 12:00, 19:00" />

        <div class="row">
          <div>
            <label for="pilotStyle">Estilo padrão</label>
            <select id="pilotStyle">
              <option value="3d" selected>3D Pixar / Disney</option>
              <option value="3d_sombrio">3D Sombrio (Coraline / Dark)</option>
              <option value="terror_gotico">Terror Gótico / Dark Fantasy</option>
              <option value="noir">Cinema Noir / Mistério</option>
              <option value="ilustracao">Ilustração Pintada</option>
              <option value="realista">Cinema Realista</option>
              <option value="pintura">Pintura Épica</option>
            </select>
          </div>
          <div>
            <label for="pilotLead">Gerar quantos min antes?</label>
            <input id="pilotLead" type="number" value="18" min="5" max="60" />
          </div>
        </div>

        <label>Plataformas do Piloto Automático</label>
        <div>
          <label class="check"><input id="pilotYt" type="checkbox" checked /> YouTube Shorts</label>
          <label class="check"><input id="pilotTt" type="checkbox" checked /> TikTok</label>
          <label class="check"><input id="pilotKw" type="checkbox" checked /> Kwai (pacote pronto)</label>
        </div>

        <button class="cta" onclick="saveAutopilot()">💾 SALVAR PILOTO AUTOMÁTICO</button>
      </div>

      <div class="card">
        <h2>📅 Agendar Vídeo Manualmente</h2>
        <label for="schedFolder">Vídeo (escolha um já gerado OU deixe em "Gerar novo automaticamente")</label>
        <select id="schedFolder">
          <option value="">✨ Gerar história bíblica nova automaticamente na hora</option>
        </select>

        <label for="schedDate">Data e hora da publicação</label>
        <input id="schedDate" type="datetime-local" />

        <label>Publicar em:</label>
        <div>
          <label class="check"><input id="schedYt" type="checkbox" checked /> YouTube Shorts</label>
          <label class="check"><input id="schedTt" type="checkbox" checked /> TikTok</label>
          <label class="check"><input id="schedKw" type="checkbox" checked /> Kwai (pacote pronto)</label>
        </div>

        <button class="cta" onclick="addManualSchedule()">➕ ADICIONAR À FILA DE POSTAGEM</button>
      </div>
    </div>

    <div class="card">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;">
        <h2 style="margin:0;">📋 Fila de Agendamentos</h2>
        <button class="btn-sec" onclick="loadAgenda()">🔄 Atualizar</button>
      </div>
      <div id="agendaList"></div>
    </div>
  </div>

  <!-- ABA 3: CONTAS CONECTADAS -->
  <div id="tab-contas" class="tab-pane">
    <div class="grid-3">
      <div class="card">
        <h2>▶ YouTube Shorts</h2>
        <div id="ytStatus" style="margin-bottom:12px;font-size:13px;">Verificando...</div>
        <div style="font-size:12px;color:var(--muted);line-height:1.5;margin-bottom:14px;">
          Upload 100% oficial via <strong>YouTube Data API v3</strong> com agendamento nativo (<code>publishAt</code>): mesmo se você desligar o PC depois do envio, o YouTube publica no horário exato!
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;">
          <button class="btn-sec" onclick="connectYouTube()">🔗 Conectar YouTube</button>
          <button class="btn-sec btn-danger" onclick="disconnectYouTube()">Desconectar</button>
        </div>
      </div>

      <div class="card">
        <h2>🎵 TikTok</h2>
        <div id="ttStatus" style="margin-bottom:12px;font-size:13px;">Verificando...</div>
        <div style="font-size:12px;color:var(--muted);line-height:1.5;margin-bottom:14px;">
          Upload oficial via <strong>TikTok Content Posting API v2</strong>. Em apps sem auditoria, o vídeo vai para a Caixa de Entrada/Rascunhos do app TikTok no celular (1 toque para postar); após auditoria, publica direto!
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;">
          <button class="btn-sec" onclick="connectTikTok()">🔗 1. Abrir Login TikTok</button>
          <button class="btn-sec btn-danger" onclick="disconnectTikTok()">Desconectar</button>
        </div>
        <div style="margin-top:12px;padding-top:10px;border-top:1px solid #2b241d;">
          <label for="ttCallbackUrl" style="margin-top:0;">2. Após autorizar, cole a URL da barra de endereço:</label>
          <input id="ttCallbackUrl" type="text" placeholder="https://example.com/oauth/tiktok/callback?code=..." />
          <button class="btn-sec" style="margin-top:8px;width:100%;" onclick="finishTikTokFromUrl()">✅ Concluir Conexão TikTok</button>
        </div>
      </div>

      <div class="card">
        <h2>🧡 Kwai</h2>
        <div style="margin-bottom:12px;"><span class="badge b-warn">Pacote 1-Clique (sem API pública)</span></div>
        <div style="font-size:12px;color:var(--muted);line-height:1.5;margin-bottom:14px;">
          O Kwai não possui API pública de upload para criadores independentes. Por isso o sistema cria automaticamente o arquivo <code>kwai_pronto.txt</code> com legenda + hashtags e copia tudo em 1 clique para você soltar no Kwai Studio.
        </div>
        <a href="https://studio.kwai.com/" target="_blank" style="text-decoration:none;">
          <button class="btn-sec">🌐 Abrir Kwai Studio</button>
        </a>
      </div>
    </div>

    <div class="card" style="margin-top:18px;">
      <h2>📖 Passo a passo rápido para ativar YouTube e TikTok</h2>
      <div style="font-size:13px;color:var(--muted);line-height:1.65;">
        <strong>YouTube (3 min, grátis):</strong> Crie um projeto no <a href="https://console.cloud.google.com/" target="_blank" style="color:var(--gold);">Google Cloud Console</a> → ative a <em>YouTube Data API v3</em> → crie credencial <em>ID do cliente OAuth (App para computador)</em> → baixe o JSON e salve como <code>credentials/youtube_client_secret.json</code> → clique em <strong>Conectar YouTube</strong> acima.<br/>
        <strong>TikTok (3 min, grátis):</strong> Crie um app no <a href="https://developers.tiktok.com/" target="_blank" style="color:var(--gold);">TikTok for Developers</a> → adicione <em>Content Posting API</em> e <em>Login Kit</em> → coloque Redirect URI <code>https://example.com/oauth/tiktok/callback</code> → cole <code>TIKTOK_CLIENT_KEY</code> e <code>TIKTOK_CLIENT_SECRET</code> no <code>.env</code> → clique em <strong>1. Abrir Login TikTok</strong> acima.<br/>
        <em>Guia detalhado salvo em <code>GUIA_CONTAS_YOUTUBE_TIKTOK_KWAI.md</code> na pasta do projeto.</em>
      </div>
    </div>
  </div>

  <!-- ABA 4: LOTE SEMANAL (FOOOCUS COLAB) -->
  <div id="tab-lote" class="tab-pane">
    <div class="grid-eq" style="margin-bottom:18px;">
      <div class="card">
        <h2>🔥 Conexão Fooocus (Google Colab GPU T4)</h2>
        <div style="font-size:12.5px;color:var(--muted);line-height:1.55;margin-bottom:10px;">
          Suba o arquivo <code>fooocus_colab_api.ipynb</code> no <a href="https://colab.research.google.com/" target="_blank" style="color:var(--gold);">Google Colab</a> (GPU T4 grátis), execute tudo e cole abaixo o link <code>https://xxxx.trycloudflare.com</code> exibido na Célula 2.
        </div>

        <label for="fooocusUrl">Link público do Fooocus Colab</label>
        <input id="fooocusUrl" type="text" placeholder="https://xxxx-xxxx.trycloudflare.com" />

        <label for="fooocusPerf">Qualidade / Velocidade no Fooocus</label>
        <select id="fooocusPerf">
          <option value="Speed" selected>Speed (Recomendado — rápido e ótima qualidade)</option>
          <option value="Quality">Quality (Mais detalhado, ~2x mais tempo)</option>
          <option value="Extreme Speed">Extreme Speed (Ultra rápido para lotes grandes)</option>
        </select>

        <div style="display:flex;gap:8px;margin-top:12px;flex-wrap:wrap;">
          <button class="btn-sec" onclick="saveFooocusConfig()">💾 Salvar Link</button>
          <button id="fooocusTestBtn" class="btn-sec" onclick="testFooocus()">🔍 Testar Conexão</button>
        </div>
        <div id="fooocusStatus" style="margin-top:10px;font-size:12.5px;color:var(--muted);"></div>
      </div>

      <div class="card">
        <h2>📦 Gerar Semana Inteira + Agendar Tudo</h2>
        <div class="row">
          <div>
            <label for="batchStartDate">Data de início</label>
            <input id="batchStartDate" type="date" style="width:100%;background:#100e0c;color:var(--text);border:1px solid #352d25;border-radius:10px;padding:10px 12px;font-size:13.5px;" />
          </div>
          <div>
            <label for="batchDays">Quantos dias?</label>
            <input id="batchDays" type="number" value="7" min="1" max="14" oninput="updateBatchCountPreview()" />
          </div>
        </div>

        <label for="batchTimes">Horários por dia (ex: <code>19:00</code> = 7 vídeos | <code>12:00, 19:00</code> = 14 vídeos)</label>
        <input id="batchTimes" type="text" value="19:00" placeholder="19:00 ou 12:00, 19:00" oninput="updateBatchCountPreview()" />

        <div class="row">
          <div>
            <label for="batchStyle">Estilo visual</label>
            <select id="batchStyle">
              <option value="3d" selected>3D Pixar / Disney</option>
              <option value="3d_sombrio">3D Sombrio (Coraline / Dark)</option>
              <option value="terror_gotico">Terror Gótico / Dark Fantasy</option>
              <option value="noir">Cinema Noir / Mistério</option>
              <option value="ilustracao">Ilustração Pintada</option>
              <option value="realista">Cinema Realista</option>
              <option value="pintura">Pintura Épica</option>
              <option value="alternar">✨ Alternar entre estilos</option>
            </select>
          </div>
          <div>
            <label for="batchDuration">Duração alvo</label>
            <select id="batchDuration">
              <option value="72" selected>Ideal (~65–80s — monetização)</option>
              <option value="65">Médio (~62–72s)</option>
              <option value="85">Longo (~80–95s)</option>
            </select>
          </div>
        </div>

        <label for="batchShots">Imagens por vídeo (retomável se o Colab cair)</label>
        <select id="batchShots" onchange="updateBatchCountPreview()">
          <option value="2" selected>12 imagens — 2 por cena (Plano aberto + Close — maior retenção)</option>
          <option value="1">6 imagens — 1 por cena (Geração 2x mais rápida no Colab)</option>
        </select>

        <label>Agendar para:</label>
        <div>
          <label class="check"><input id="batchYt" type="checkbox" checked /> YouTube Shorts</label>
          <label class="check"><input id="batchTt" type="checkbox" checked /> TikTok</label>
          <label class="check"><input id="batchKw" type="checkbox" checked /> Kwai</label>
        </div>
        <div>
          <label class="check"><input id="batchMusic" type="checkbox" checked /> Trilha sonora instrumental</label>
          <label class="check"><input id="batchYtNative" type="checkbox" checked /> Já subir agendado no YouTube (publishAt)</label>
        </div>

        <div id="batchPreviewCount" style="margin-top:10px;font-size:12.5px;color:var(--gold);font-weight:600;"></div>

        <div style="display:flex;gap:8px;margin-top:12px;">
          <button id="batchStartBtn" class="cta" style="margin-top:0;flex:1;" onclick="startWeeklyBatch()">📦 GERAR SEMANA INTEIRA + AGENDAR</button>
          <button id="batchCancelBtn" class="btn-sec btn-danger" style="display:none;" onclick="cancelWeeklyBatch()">🛑 Cancelar</button>
        </div>
      </div>
    </div>

    <div class="card">
      <h2>📊 Progresso do Lote Semanal</h2>
      <div class="status" id="batchStatus">Pronto para gerar um lote semanal de vídeos.</div>
      <div class="bar-bg"><div class="bar-fill" id="batchBar"></div></div>
      <div class="logs" id="batchLogs" style="height:175px;">Cole o link do Fooocus acima, escolha os dias/horários e clique em Gerar Semana Inteira...</div>
      <div id="batchDoneList" style="margin-top:12px;"></div>
    </div>
  </div>

  <!-- ABA 5: PERFIS & NICHOS -->
  <div id="tab-perfis" class="tab-pane">
    <div class="grid-eq">
      <div class="card">
        <h2>🎭 Meus Canais / Perfis Isolados</h2>
        <div style="font-size:12.5px;color:var(--muted);line-height:1.5;margin-bottom:12px;">
          Cada perfil tem sua própria pasta de vídeos, histórico, agenda, piloto automático e contas YouTube/TikTok separadas.
          Seu canal bíblico original continua 100% intacto!
        </div>
        <div id="profilesList"></div>
      </div>

      <div class="card">
        <h2 id="profileFormTitle">➕ Criar Novo Perfil / Nicho</h2>
        <div style="font-size:12px;color:var(--muted);margin-bottom:8px;">Comece de um modelo pronto (ou crie totalmente livre):</div>
        <div class="tpl-grid" id="nicheTemplateButtons"></div>

        <input id="profId" type="hidden" value="" />
        <div class="row">
          <div>
            <label for="profName">Nome do canal / marca d'água</label>
            <input id="profName" type="text" placeholder="Ex: Contos Sombrios" />
          </div>
          <div>
            <label for="profHandle">@Handle do canal (opcional)</label>
            <input id="profHandle" type="text" placeholder="Ex: @contossombrios" />
          </div>
        </div>

        <div class="row">
          <div>
            <label for="profNicheKey">Tipo de nicho</label>
            <select id="profNicheKey">
              <option value="terror">👻 Terror & Sombrio</option>
              <option value="misterio">🕵️ Mistério & Histórias Reais</option>
              <option value="autoajuda">🧠 Autoajuda & Estoicismo</option>
              <option value="biblico">📖 Histórias Bíblicas</option>
              <option value="livre">✨ Personalizado / Livre</option>
            </select>
          </div>
          <div>
            <label for="profEmoji">Ícone / Emoji</label>
            <input id="profEmoji" type="text" value="👻" />
          </div>
        </div>

        <label for="profNicheDesc">Diretrizes livres do nicho (o que a IA deve criar e como contar as histórias)</label>
        <textarea id="profNicheDesc" rows="3" placeholder="Ex: Contos curtos de terror psicológico, lendas urbanas sombrias e reviravoltas de gelar a espinha..."></textarea>

        <label for="profTone">Tom da narração</label>
        <input id="profTone" type="text" placeholder="Ex: Narração sombria, tensa e hipnótica com pausas dramáticas." />

        <div class="row">
          <div>
            <label for="profStyle">Estilo visual padrão</label>
            <select id="profStyle">
              <option value="3d">3D Pixar / Disney</option>
              <option value="3d_sombrio">3D Sombrio (Coraline / Dark)</option>
              <option value="terror_gotico">Terror Gótico / Dark Fantasy</option>
              <option value="noir">Cinema Noir / Mistério</option>
              <option value="ilustracao">Ilustração Pintada</option>
              <option value="realista">Cinema Realista</option>
              <option value="pintura">Pintura Épica</option>
            </select>
          </div>
          <div>
            <label for="profMood">Clima da trilha sonora</label>
            <select id="profMood">
              <option value="celestial">Celestial / Emotivo</option>
              <option value="terror">Terror / Sombrio Profundo</option>
              <option value="tensao">Suspense / Mistério</option>
              <option value="calmo">Calmo / Autoajuda</option>
              <option value="epico">Épico Cinematográfico</option>
            </select>
          </div>
        </div>

        <div class="row">
          <div>
            <label for="profVoice">Voz padrão</label>
            <select id="profVoice">
              <option value="pt-BR-AntonioNeural">Antônio (Masculina Grave)</option>
              <option value="pt-BR-FranciscaNeural">Francisca (Feminina Emotiva)</option>
              <option value="pt-BR-ThalitaMultilingualNeural">Thalita (Feminina Moderna)</option>
            </select>
          </div>
          <div>
            <label for="profColor">Cor de destaque das legendas</label>
            <input id="profColor" type="color" value="#FFD447" style="height:40px;padding:4px;" />
          </div>
        </div>

        <div class="row">
          <div>
            <label for="profRate">Velocidade da voz (ex: -5% mais lenta)</label>
            <input id="profRate" type="text" value="-2%" />
          </div>
          <div>
            <label for="profPitch">Tom da voz (ex: -8Hz mais grave)</label>
            <input id="profPitch" type="text" value="-4Hz" />
          </div>
        </div>

        <label for="profHashtags">Hashtags padrão (separadas por espaço)</label>
        <input id="profHashtags" type="text" placeholder="#terror #sombrio #suspense #shorts" />

        <label for="profSeeds">Banco de temas próprios (opcional — 1 tema por linha; se vazio, a IA cria infinitos temas do nicho)</label>
        <textarea id="profSeeds" rows="3" placeholder="Opcional: liste ideias específicas de histórias para este canal..."></textarea>

        <label class="check">
          <input id="profBadge" type="checkbox" />
          <span>Mostrar selo/etiqueta no topo do vídeo (ex.: referência bíblica ou ano/local)</span>
        </label>

        <div style="display:flex;gap:8px;margin-top:12px;">
          <button class="cta" style="margin-top:0;flex:1;" onclick="saveProfileForm()">💾 SALVAR PERFIL</button>
          <button class="btn-sec" onclick="resetProfileForm()">Limpar</button>
        </div>
      </div>
    </div>
  </div>
</div>

<script>
  let selectedStyle = "3d";
  let currentVideo = null;
  let allVideos = [];
  let polling = null;
  let allProfiles = [];
  let nicheTemplates = {};
  let activeProfileId = localStorage.getItem("autovideo_profile_id") || "biblico";

  function pq() {
    return "profile=" + encodeURIComponent(activeProfileId || "biblico");
  }

  function getActiveProfileObj() {
    return allProfiles.find(p => p.id === activeProfileId) || allProfiles[0] || null;
  }

  function selectVisualStyleButton(styleKey) {
    const btns = document.querySelectorAll(".style-btn");
    let matched = false;
    btns.forEach(b => {
      const isMatch = b.dataset.style === styleKey;
      b.classList.toggle("active", isMatch);
      if (isMatch) matched = true;
    });
    selectedStyle = matched ? styleKey : "3d";
    if (!matched && btns.length) btns[0].classList.add("active");
  }

  function applyActiveProfileToUI() {
    const prof = getActiveProfileObj();
    if (!prof) return;
    document.getElementById("activeProfileSummary").textContent =
      `${prof.niche_key.toUpperCase()} · estilo: ${prof.default_style} · trilha: ${prof.music_mood}` +
      (prof.handle ? ` · ${prof.handle}` : "");
    document.getElementById("topicLabel").textContent =
      `Tema / História para ${prof.emoji || "🎬"} ${prof.name} (deixe vazio para sortear uma inédita do nicho)`;
    selectVisualStyleButton(prof.default_style || "3d");
    const voiceEl = document.getElementById("voice");
    if (voiceEl && prof.default_voice) voiceEl.value = prof.default_voice;
    const moodEl = document.getElementById("musicMood");
    if (moodEl && prof.music_mood) moodEl.value = prof.music_mood;
    const batchStyleEl = document.getElementById("batchStyle");
    if (batchStyleEl && prof.default_style) batchStyleEl.value = prof.default_style;
  }

  async function loadProfiles() {
    const data = await (await fetch("/api/profiles")).json();
    allProfiles = data.profiles || [];
    nicheTemplates = data.templates || {};
    if (!allProfiles.some(p => p.id === activeProfileId) && allProfiles.length) {
      activeProfileId = allProfiles[0].id;
    }
    localStorage.setItem("autovideo_profile_id", activeProfileId);

    const sel = document.getElementById("activeProfileSelect");
    sel.innerHTML = allProfiles.map(p =>
      `<option value="${p.id}" ${p.id === activeProfileId ? "selected" : ""}>${p.emoji || "🎬"} ${p.name} (${p.niche_key})</option>`
    ).join("");
    applyActiveProfileToUI();
    renderProfilesTab();
  }

  async function switchProfile(pid) {
    activeProfileId = pid || "biblico";
    localStorage.setItem("autovideo_profile_id", activeProfileId);
    currentVideo = null;
    applyActiveProfileToUI();
    await Promise.all([loadVideos(), loadAutopilot(), loadAgenda(), loadAccounts()]);
    renderProfilesTab();
  }

  function openNewProfileForm() {
    resetProfileForm();
    applyNicheTemplate("terror");
    openTab("perfis", document.querySelector('[data-tab="perfis"]'));
  }

  function applyNicheTemplate(nicheKey) {
    const tpl = nicheTemplates[nicheKey];
    if (!tpl) return;
    document.getElementById("profNicheKey").value = nicheKey;
    document.getElementById("profEmoji").value = tpl.emoji || "🎬";
    document.getElementById("profNicheDesc").value = tpl.niche_description || "";
    document.getElementById("profTone").value = tpl.tone_instructions || "";
    document.getElementById("profStyle").value = tpl.default_style || "3d";
    document.getElementById("profMood").value = tpl.music_mood || "epico";
    document.getElementById("profVoice").value = tpl.default_voice || "pt-BR-AntonioNeural";
    document.getElementById("profRate").value = tpl.tts_rate || "-2%";
    document.getElementById("profPitch").value = tpl.tts_pitch || "-4Hz";
    document.getElementById("profColor").value = tpl.caption_highlight_color || "#FFD447";
    document.getElementById("profHashtags").value = (tpl.default_hashtags || []).join(" ");
    document.getElementById("profBadge").checked = !!tpl.show_top_badge;
  }

  function resetProfileForm() {
    document.getElementById("profId").value = "";
    document.getElementById("profileFormTitle").textContent = "➕ Criar Novo Perfil / Nicho";
    document.getElementById("profName").value = "";
    document.getElementById("profHandle").value = "";
    document.getElementById("profSeeds").value = "";
  }

  function editProfileInForm(pid) {
    const p = allProfiles.find(x => x.id === pid);
    if (!p) return;
    document.getElementById("profId").value = p.id;
    document.getElementById("profileFormTitle").textContent = `✏️ Editando: ${p.emoji || "🎬"} ${p.name}`;
    document.getElementById("profName").value = p.name || "";
    document.getElementById("profHandle").value = p.handle || "";
    document.getElementById("profNicheKey").value = p.niche_key || "livre";
    document.getElementById("profEmoji").value = p.emoji || "🎬";
    document.getElementById("profNicheDesc").value = p.niche_description || "";
    document.getElementById("profTone").value = p.tone_instructions || "";
    document.getElementById("profStyle").value = p.default_style || "3d";
    document.getElementById("profMood").value = p.music_mood || "celestial";
    document.getElementById("profVoice").value = p.default_voice || "pt-BR-AntonioNeural";
    document.getElementById("profRate").value = p.tts_rate || "-2%";
    document.getElementById("profPitch").value = p.tts_pitch || "-4Hz";
    document.getElementById("profColor").value = p.caption_highlight_color || "#FFD447";
    document.getElementById("profHashtags").value = (p.default_hashtags || []).join(" ");
    document.getElementById("profSeeds").value = (p.seed_topics || []).join("\\n");
    document.getElementById("profBadge").checked = !!p.show_top_badge;
  }

  async function saveProfileForm() {
    const existingId = document.getElementById("profId").value.trim();
    const payload = {
      id: existingId || undefined,
      name: document.getElementById("profName").value.trim(),
      handle: document.getElementById("profHandle").value.trim(),
      niche_key: document.getElementById("profNicheKey").value,
      emoji: document.getElementById("profEmoji").value.trim() || "🎬",
      niche_description: document.getElementById("profNicheDesc").value.trim(),
      tone_instructions: document.getElementById("profTone").value.trim(),
      default_style: document.getElementById("profStyle").value,
      music_mood: document.getElementById("profMood").value,
      default_voice: document.getElementById("profVoice").value,
      tts_rate: document.getElementById("profRate").value.trim() || "-2%",
      tts_pitch: document.getElementById("profPitch").value.trim() || "-4Hz",
      caption_highlight_color: document.getElementById("profColor").value,
      default_hashtags: document.getElementById("profHashtags").value.trim(),
      seed_topics: document.getElementById("profSeeds").value,
      show_top_badge: document.getElementById("profBadge").checked
    };
    if (!payload.name) { alert("Informe o nome do canal/perfil."); return; }

    const endpoint = existingId ? "/api/profiles/update" : "/api/profiles/create";
    const res = await fetch(endpoint, {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(payload)
    });
    const data = await res.json();
    if (!res.ok) { alert(data.error || "Erro ao salvar perfil."); return; }
    await loadProfiles();
    await switchProfile(data.id);
    resetProfileForm();
    alert(`Perfil "${data.name}" salvo e ativado!`);
  }

  async function removeProfile(pid, name) {
    if (!confirm(`Remover o perfil "${name}" da lista? (Os vídeos já gerados ficam seguros na pasta profiles/${pid}.)`)) return;
    const res = await fetch("/api/profiles/delete", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({id: pid})
    });
    const data = await res.json();
    if (!res.ok) { alert(data.error || "Não foi possível excluir."); return; }
    if (activeProfileId === pid) activeProfileId = "biblico";
    await loadProfiles();
    await switchProfile(activeProfileId);
  }

  function renderProfilesTab() {
    const tplBox = document.getElementById("nicheTemplateButtons");
    if (tplBox && nicheTemplates) {
      tplBox.innerHTML = Object.entries(nicheTemplates).map(([k, t]) =>
        `<button type="button" class="tpl-btn" onclick="applyNicheTemplate('${k}')"><strong>${t.emoji} ${t.label}</strong><div style="font-size:11px;color:var(--muted);margin-top:2px;">${t.default_style} · ${t.music_mood}</div></button>`
      ).join("");
    }
    const listBox = document.getElementById("profilesList");
    if (!listBox) return;
    listBox.innerHTML = allProfiles.map(p => {
      const isAct = p.id === activeProfileId;
      return `
        <div class="list-item" style="${isAct ? 'border-color:var(--gold);background:#201a10;' : ''}">
          <div style="flex:1;min-width:200px;">
            <div><strong>${p.emoji || "🎬"} ${p.name}</strong> ${isAct ? '<span class="badge b-ok">Ativo</span>' : ''} <span class="badge">${p.niche_key}</span></div>
            <div style="font-size:11.5px;color:var(--muted);margin-top:3px;">${p.handle || "sem @handle"} · estilo: ${p.default_style} · trilha: ${p.music_mood}</div>
          </div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            ${isAct ? '' : `<button class="btn-sec" onclick="switchProfile('${p.id}')">Usar</button>`}
            <button class="btn-sec" onclick="editProfileInForm('${p.id}')">✏️</button>
            ${p.id === 'biblico' ? '' : `<button class="btn-sec btn-danger" onclick='removeProfile(${JSON.stringify(p.id)}, ${JSON.stringify(p.name)})'>🗑️</button>`}
          </div>
        </div>
      `;
    }).join("");
  }

  function openTab(name, btn) {
    document.querySelectorAll(".tab-pane").forEach(p => p.classList.remove("active"));
    document.querySelectorAll(".tab-btn").forEach(b => b.classList.remove("active"));
    document.getElementById("tab-" + name).classList.add("active");
    if (btn) btn.classList.add("active");
    if (name === "lote") { loadFooocusConfig(); pollBatchStatus(); }
    if (name === "agenda") { loadAutopilot(); loadAgenda(); }
    if (name === "contas") { loadAccounts(); }
    if (name === "perfis") { renderProfilesTab(); }
  }

  document.querySelectorAll(".style-btn").forEach(btn => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".style-btn").forEach(b => b.classList.remove("active"));
      btn.classList.add("active");
      selectedStyle = btn.dataset.style;
    });
  });

  function showVideo(item) {
    if (!item || !item.url) return;
    currentVideo = item;
    document.getElementById("player").src = item.url + "?t=" + Date.now();
    document.getElementById("videoMeta").innerHTML =
      `<strong style="color:#ffd447">${item.title || item.folder}</strong><br>${item.bible_reference || ""}`;
    document.getElementById("videoActions").style.display = "flex";
  }

  async function loadVideos() {
    const res = await fetch("/api/videos?" + pq());
    allVideos = await res.json();
    const box = document.getElementById("historyList");
    const sel = document.getElementById("schedFolder");
    sel.innerHTML = '<option value="">✨ Gerar história inédita deste nicho automaticamente na hora</option>' +
      allVideos.map(v => `<option value="${v.folder}">${v.title} (${v.folder})</option>`).join("");

    if (!allVideos.length) {
      box.innerHTML = '<div style="font-size:12px;color:#777">Nenhum vídeo ainda.</div>';
      currentVideo = null;
      const player = document.getElementById("player");
      player.pause(); player.removeAttribute("src"); player.load();
      document.getElementById("videoMeta").textContent = "O vídeo pronto aparecerá aqui";
      document.getElementById("videoActions").style.display = "none";
      return;
    }
    box.innerHTML = allVideos.slice(0, 12).map(v => `
      <div class="list-item" style="cursor:pointer;" onclick='showVideo(${JSON.stringify(v).replace(/'/g, "&apos;")})'>
        <div style="flex:1;min-width:150px;">
          <div style="font-size:12.5px;">${v.title}</div>
          <div style="font-size:11px;color:var(--gold);">${v.bible_reference || v.style || ""} · ${v.size_mb} MB</div>
        </div>
        <div style="display:flex;align-items:center;gap:6px;">
          <span title="Assistir">▶</span>
          <button class="btn-sec btn-danger" style="padding:4px 8px;font-size:12px;" title="Apagar vídeo e remover do histórico"
            onclick='deleteVideo(event, ${JSON.stringify(v.folder)}, ${JSON.stringify(v.title)})'>🗑️</button>
        </div>
      </div>
    `).join("");
    if (!currentVideo || !allVideos.some(v => v.folder === currentVideo.folder)) {
      showVideo(allVideos[0]);
    }
  }

  async function deleteVideo(ev, folder, title) {
    ev.stopPropagation();
    if (!confirm(`Apagar permanentemente "${title}" e remover do histórico de histórias já criadas?`)) return;
    if (currentVideo && currentVideo.folder === folder) {
      const player = document.getElementById("player");
      player.pause();
      player.removeAttribute("src");
      player.load();
      currentVideo = null;
    }
    const res = await fetch("/api/videos/delete", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({folder, profile_id: activeProfileId})
    });
    const data = await res.json();
    if (!res.ok) {
      alert(data.error || "Não foi possível apagar o vídeo.");
      return;
    }
    await loadVideos();
  }

  function quickScheduleCurrent() {
    if (!currentVideo) return;
    document.getElementById("schedFolder").value = currentVideo.folder;
    const d = new Date(Date.now() + 30 * 60000);
    const localIso = new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
    document.getElementById("schedDate").value = localIso;
    openTab("agenda", document.querySelector('[data-tab="agenda"]'));
  }

  async function copyCaptionCurrent() {
    if (!currentVideo) return;
    const text = (currentVideo.kwai_caption || currentVideo.title).replace(/\\s*#kwai\\b/gi, "").trim();
    await navigator.clipboard.writeText(text);
    alert("Título, descrição e hashtags copiados! É só colar no TikTok.");
  }

  async function openTikTokStudioCurrent() {
    if (!currentVideo) return;
    const text = (currentVideo.kwai_caption || currentVideo.title).replace(/\\s*#kwai\\b/gi, "").trim();
    try { await navigator.clipboard.writeText(text); } catch (_) {}
    await fetch("/api/open-folder", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({folder: currentVideo.folder, profile_id: activeProfileId})
    });
    window.open("https://www.tiktok.com/tiktokstudio/upload", "_blank");
    alert("Legenda + hashtags copiadas! A pasta com o vídeo selecionado e o TikTok Studio foram abertos — arraste o MP4, dê Ctrl+V e clique em Agendar.");
  }

  async function copyKwaiCurrent() {
    if (!currentVideo) return;
    await navigator.clipboard.writeText(currentVideo.kwai_caption || currentVideo.title);
    await fetch("/api/open-folder", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({folder: currentVideo.folder, profile_id: activeProfileId})
    });
    window.open("https://studio.kwai.com/", "_blank");
    alert("Legenda + hashtags copiadas! A pasta do vídeo e o Kwai Studio foram abertos.");
  }

  async function openCurrentFolder() {
    if (!currentVideo) return;
    await fetch("/api/open-folder", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({folder: currentVideo.folder, profile_id: activeProfileId})
    });
  }

  async function startGeneration() {
    const btn = document.getElementById("goBtn");
    btn.disabled = true;
    document.getElementById("errBox").style.display = "none";
    const res = await fetch("/api/generate", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        profile_id: activeProfileId,
        topic: document.getElementById("topic").value.trim(),
        source_text: document.getElementById("sourceText").value.trim(),
        style: selectedStyle,
        voice: document.getElementById("voice").value,
        duration: parseInt(document.getElementById("duration").value, 10),
        visual_shots_per_scene: parseInt(document.getElementById("shotsPerScene").value, 10) || 2,
        music_mood: document.getElementById("musicMood").value,
        music: document.getElementById("music").checked
      })
    });
    if (!res.ok) { alert("Erro: " + await res.text()); btn.disabled = false; return; }
    if (!polling) polling = setInterval(pollStatus, 1000);
    pollStatus();
  }

  let wasRunning = false;
  async function pollStatus() {
    const st = await (await fetch("/api/status")).json();
    document.getElementById("bar").style.width = (st.percent || 0) + "%";
    document.getElementById("status").textContent = st.status_text || "";
    const logEl = document.getElementById("logs");
    const newLogs = (st.logs || []).join("\\n");
    if (logEl.textContent !== newLogs) {
      logEl.textContent = newLogs;
      logEl.scrollTop = logEl.scrollHeight;
    }
    const errBox = document.getElementById("errBox");
    errBox.style.display = st.error ? "block" : "none";
    errBox.textContent = st.error || "";
    document.getElementById("goBtn").disabled = st.running;

    // Se a aba Agenda estiver aberta ou algo estiver rodando, atualiza a fila ao vivo!
    const agendaVisible = document.getElementById("tab-agenda").classList.contains("active");
    if (st.running && agendaVisible) {
      loadAgenda();
    }
    if (wasRunning && !st.running) {
      if (st.last_video) showVideo(st.last_video);
      loadVideos();
      if (agendaVisible) loadAgenda();
    }
    wasRunning = !!st.running;
  }

  // --- AGENDA & PILOTO AUTOMÁTICO ---
  async function loadAutopilot() {
    const cfg = await (await fetch("/api/autopilot?" + pq())).json();
    document.getElementById("pilotEnabled").checked = !!cfg.enabled;
    document.getElementById("pilotLabel").textContent = "Piloto Automático: " + (cfg.enabled ? "LIGADO ✅" : "DESLIGADO");
    document.getElementById("pilotTimes").value = (cfg.daily_times || ["12:00", "19:00"]).join(", ");
    document.getElementById("pilotStyle").value = cfg.style || "3d";
    document.getElementById("pilotLead").value = cfg.lead_minutes || 18;
    const plats = cfg.platforms || [];
    document.getElementById("pilotYt").checked = plats.includes("youtube");
    document.getElementById("pilotTt").checked = plats.includes("tiktok");
    document.getElementById("pilotKw").checked = plats.includes("kwai");
  }

  async function saveAutopilot() {
    const platforms = [];
    if (document.getElementById("pilotYt").checked) platforms.push("youtube");
    if (document.getElementById("pilotTt").checked) platforms.push("tiktok");
    if (document.getElementById("pilotKw").checked) platforms.push("kwai");
    const res = await fetch("/api/autopilot", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        profile_id: activeProfileId,
        enabled: document.getElementById("pilotEnabled").checked,
        daily_times: document.getElementById("pilotTimes").value,
        style: document.getElementById("pilotStyle").value,
        lead_minutes: parseInt(document.getElementById("pilotLead").value, 10) || 18,
        platforms
      })
    });
    if (res.ok) {
      await loadAutopilot();
      await loadAgenda();
      alert("Configurações do Piloto Automático salvas para este perfil!");
    }
  }

  async function addManualSchedule() {
    const dt = document.getElementById("schedDate").value;
    if (!dt) { alert("Escolha a data e hora do agendamento."); return; }
    const platforms = [];
    if (document.getElementById("schedYt").checked) platforms.push("youtube");
    if (document.getElementById("schedTt").checked) platforms.push("tiktok");
    if (document.getElementById("schedKw").checked) platforms.push("kwai");
    if (!platforms.length) { alert("Selecione pelo menos uma plataforma."); return; }

    const res = await fetch("/api/agenda/add", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        profile_id: activeProfileId,
        folder: document.getElementById("schedFolder").value || null,
        scheduled_at: dt,
        platforms
      })
    });
    if (!res.ok) { alert("Erro: " + await res.text()); return; }
    loadAgenda();
  }

  async function loadAgenda() {
    const items = await (await fetch("/api/agenda?" + pq())).json();
    const box = document.getElementById("agendaList");
    if (!items.length) {
      box.innerHTML = '<div style="font-size:13px;color:var(--muted);">Nenhum vídeo agendado ainda. Ligue o Piloto Automático ou agende manualmente acima.</div>';
      return;
    }
    box.innerHTML = items.map(it => {
      const stClass = it.status === "published" ? "b-ok" : (it.status === "failed" ? "b-err" : "b-warn");
      const platHtml = (it.platforms || []).map(p => {
        const r = (it.results || {})[p];
        if (!r) return `<span class="badge">${p}: aguardando</span>`;
        if (r.ok) {
          const link = r.url ? ` <a href="${r.url}" target="_blank" style="color:var(--ok);">abrir</a>` : "";
          return `<span class="badge b-ok">${p}: ok${link}</span>`;
        }
        return `<span class="badge b-err" title="${(r.error || '').replace(/"/g, '&quot;')}">${p}: erro</span>`;
      }).join("");
      const isBusy = it.status === "generating" || it.status === "publishing";
      const pct = Math.max(0, Math.min(100, parseInt(it.progress_pct || (isBusy ? 8 : 0), 10)));
      const pMsg = it.progress_msg || (it.status === "generating" ? "Gerando vídeo em andamento..." : "Publicando...");
      const progressBlock = isBusy
        ? `<div style="margin-top:8px;max-width:520px;">
             <div style="font-size:12px;color:var(--gold);font-weight:600;">⏳ ${pct}% — ${pMsg}</div>
             <div class="bar-bg" style="height:7px;margin-top:5px;"><div class="bar-fill" style="width:${pct}%;"></div></div>
           </div>`
        : (it.progress_msg && it.status !== "scheduled"
            ? `<div style="font-size:11.5px;color:var(--muted);margin-top:4px;">${it.progress_msg}</div>`
            : "");

      const fullCaption = ((it.title || "") + "\\n\\n" + (it.description || "") + "\\n\\n" + (it.hashtags || []).join(" ")).trim();
      const ttResult = (it.results || {}).tiktok;
      const ttPending = (it.platforms || []).includes("tiktok") && !(ttResult && ttResult.ok) && !!it.folder;
      const ttButtons = ttPending
        ? `<button class="btn-sec" title="Copia legenda, seleciona o MP4 na pasta e abre o agendamento nativo do TikTok Studio" onclick='openTikTokStudioAgenda(${JSON.stringify(it.folder)}, ${JSON.stringify(fullCaption)}, ${JSON.stringify(it.scheduled_at.replace("T", " "))})'>🌐 TikTok Studio</button>
           <button class="btn-sec" ${isBusy ? "disabled" : ""} title="Envia agora pela API só para o TikTok (sem mexer no YouTube)" onclick='sendTikTokOnly(${JSON.stringify(it.id)}, ${JSON.stringify(fullCaption)})'>🎵 Enviar p/ TikTok</button>
           <button class="btn-sec" title="Marca o TikTok como já agendado/postado para o Piloto Automático não reenviar" onclick="markTikTokOk('${it.id}')">✅ TikTok OK</button>`
        : "";

      return `
        <div class="list-item">
          <div style="flex:1;min-width:240px;">
            <div><strong>${it.title}</strong> <span class="badge ${stClass}">${it.status}</span> <span class="badge">${it.source}</span></div>
            <div style="font-size:12px;color:var(--muted);margin:4px 0;">🕒 ${it.scheduled_at.replace("T", " ")}</div>
            <div>${platHtml}</div>
            ${progressBlock}
          </div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            <button class="btn-sec" onclick='copyAgendaCaption(${JSON.stringify(fullCaption)})'>📋 Legenda</button>
            ${ttButtons}
            <button class="btn-sec" ${isBusy ? "disabled" : ""} onclick="publishNow('${it.id}')">▶ Publicar agora</button>
            <button class="btn-sec btn-danger" onclick="deleteAgenda('${it.id}')">🗑️</button>
          </div>
        </div>
      `;
    }).join("");
  }

  async function copyAgendaCaption(text) {
    await navigator.clipboard.writeText((text || "").trim());
    alert("Descrição e hashtags copiadas! É só colar no TikTok ou Kwai.");
  }

  async function openTikTokStudioAgenda(folder, caption, scheduledLabel) {
    try { await navigator.clipboard.writeText((caption || "").trim()); } catch (_) {}
    await fetch("/api/open-folder", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({folder, profile_id: activeProfileId})
    });
    window.open("https://www.tiktok.com/tiktokstudio/upload", "_blank");
    alert(`Legenda + hashtags copiadas e pasta do vídeo aberta!\\n\\nNo TikTok Studio: arraste o video_final.mp4, dê Ctrl+V na legenda e agende para ${scheduledLabel}.\\nDepois clique em "✅ TikTok OK" aqui na agenda!`);
  }

  async function sendTikTokOnly(id, caption) {
    if (!confirm("Enviar este vídeo agora somente para o TikTok (sem mexer no YouTube)?")) return;
    try { await navigator.clipboard.writeText((caption || "").trim()); } catch (_) {}
    const res = await fetch("/api/agenda/publish-platform", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({id, platform: "tiktok", profile_id: activeProfileId})
    });
    if (!res.ok) { alert("Erro: " + await res.text()); return; }
    alert("Enviando para o TikTok! A legenda + hashtags já foram copiadas para o seu Ctrl+V.");
    setTimeout(loadAgenda, 1200);
  }

  async function markTikTokOk(id) {
    const res = await fetch("/api/agenda/mark-platform-ok", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({id, platform: "tiktok", note: "Agendado no TikTok Studio", profile_id: activeProfileId})
    });
    if (!res.ok) { alert("Erro: " + await res.text()); return; }
    loadAgenda();
  }

  async function publishNow(id) {
    if (!confirm("Publicar/processar este item agora nas plataformas selecionadas?")) return;
    await fetch("/api/agenda/publish-now", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({id, profile_id: activeProfileId})
    });
    setTimeout(loadAgenda, 1200);
  }

  async function deleteAgenda(id) {
    await fetch("/api/agenda/delete", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({id, profile_id: activeProfileId})
    });
    loadAgenda();
  }

  // --- CONTAS ---
  async function loadAccounts() {
    const data = await (await fetch("/api/accounts?" + pq())).json();
    const yt = data.youtube || {};
    document.getElementById("ytStatus").innerHTML = yt.connected
      ? `<span class="badge b-ok">Conectado: ${yt.channel_title || "YouTube"}</span>`
      : (yt.has_client_secret
          ? `<span class="badge b-warn">Pronto para conectar neste perfil (clique abaixo)</span>`
          : `<span class="badge b-err">Falta credentials/youtube_client_secret.json</span>`);

    const tt = data.tiktok || {};
    document.getElementById("ttStatus").innerHTML = tt.connected
      ? `<span class="badge b-ok">Conectado: ${tt.display_name || "TikTok"} (${tt.publish_mode})</span>`
      : (tt.has_keys
          ? `<span class="badge b-warn">Chaves no .env — clique em Conectar TikTok</span>`
          : `<span class="badge b-err">Faltam TIKTOK_CLIENT_KEY / SECRET no .env</span>`);
  }

  async function connectYouTube() {
    const res = await fetch("/api/accounts/youtube/connect", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({profile_id: activeProfileId})
    });
    const data = await res.json();
    if (!res.ok) { alert(data.error || "Erro ao conectar YouTube"); return; }
    alert("YouTube conectado: " + (data.channel_title || "OK"));
    loadAccounts();
  }

  async function disconnectYouTube() {
    await fetch("/api/accounts/youtube/disconnect", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({profile_id: activeProfileId})
    });
    loadAccounts();
  }

  async function connectTikTok() {
    const res = await fetch("/api/accounts/tiktok/auth-url?" + pq());
    const data = await res.json();
    if (!res.ok) { alert(data.error || "Erro ao iniciar login TikTok"); return; }
    window.open(data.url, "_blank");
  }

  async function finishTikTokFromUrl() {
    const val = document.getElementById("ttCallbackUrl").value.trim();
    if (!val) { alert("Cole a URL completa que abriu após autorizar no TikTok."); return; }
    const res = await fetch("/api/accounts/tiktok/complete-url", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({url: val, profile_id: activeProfileId})
    });
    const data = await res.json();
    if (!res.ok) { alert(data.error || "Erro ao concluir conexão TikTok"); return; }
    document.getElementById("ttCallbackUrl").value = "";
    alert("TikTok conectado com sucesso: " + (data.display_name || "Conta TikTok"));
    loadAccounts();
  }

  async function disconnectTikTok() {
    await fetch("/api/accounts/tiktok/disconnect", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({profile_id: activeProfileId})
    });
    loadAccounts();
  }

  // --- FOOOCUS COLAB & LOTE SEMANAL ---
  async function loadFooocusConfig() {
    const data = await (await fetch("/api/fooocus")).json();
    document.getElementById("fooocusUrl").value = data.fooocus_api_url || "";
    document.getElementById("fooocusPerf").value = data.fooocus_performance || "Speed";
    updateBatchCountPreview();
  }

  async function saveFooocusConfig() {
    const url = document.getElementById("fooocusUrl").value.trim();
    const perf = document.getElementById("fooocusPerf").value;
    const res = await fetch("/api/fooocus/save", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({url, performance: perf})
    });
    const data = await res.json();
    const el = document.getElementById("fooocusStatus");
    if (res.ok) {
      el.innerHTML = `<span class="badge b-ok">Salvo!</span> ${data.fooocus_api_url ? "Fooocus será usado como 1ª opção da cascata." : "Link removido (usando cascata padrão)."}`;
    } else {
      el.innerHTML = `<span class="badge b-err">${data.error || "Erro ao salvar"}</span>`;
    }
  }

  async function testFooocus() {
    const url = document.getElementById("fooocusUrl").value.trim();
    const el = document.getElementById("fooocusStatus");
    const btn = document.getElementById("fooocusTestBtn");
    if (!url) {
      el.innerHTML = `<span class="badge b-err">Falta o link</span> Cole primeiro o link https://xxxx.trycloudflare.com gerado na Célula 2 do Colab.`;
      return;
    }
    if (btn) btn.disabled = true;
    el.innerHTML = `<span class="badge b-warn">Testando conexão com o Colab...</span>`;
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 22000);
    try {
      const res = await fetch("/api/fooocus/test", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({url}),
        signal: ctrl.signal
      });
      const rawText = await res.text();
      let data = null;
      try { data = JSON.parse(rawText); } catch (_) {}
      if (!data) {
        el.innerHTML = `<span class="badge b-err">Erro HTTP ${res.status}</span> Reinicie o CRIAR_VIDEO.bat e tente novamente.`;
        return;
      }
      el.innerHTML = data.ok
        ? `<span class="badge b-ok">Online ✅</span> ${data.message}`
        : `<span class="badge b-err">Offline</span> ${data.message}`;
    } catch (err) {
      const msg = (err && err.name === "AbortError")
        ? "Tempo esgotado (22s). Verifique se a Célula 2 do Colab ainda está ativa e se o CRIAR_VIDEO.bat está aberto."
        : ("Falha na comunicação com o painel local: " + (err && err.message ? err.message : err) + ". Feche e abra o CRIAR_VIDEO.bat.");
      el.innerHTML = `<span class="badge b-err">Erro</span> ${msg}`;
    } finally {
      clearTimeout(timer);
      if (btn) btn.disabled = false;
    }
  }

  function updateBatchCountPreview() {
    const days = Math.max(1, Math.min(14, parseInt(document.getElementById("batchDays").value, 10) || 7));
    const times = (document.getElementById("batchTimes").value || "").split(",").map(s => s.trim()).filter(Boolean);
    const shots = parseInt(document.getElementById("batchShots").value, 10) || 2;
    const total = days * Math.max(1, times.length);
    const totalImgs = total * 6 * shots;
    document.getElementById("batchPreviewCount").textContent =
      `Resumo: até ${total} vídeo(s) inédito(s) (${totalImgs} imagens no total) com retomada automática caso o Colab/PC caia.`;
  }

  async function startWeeklyBatch() {
    const platforms = [];
    if (document.getElementById("batchYt").checked) platforms.push("youtube");
    if (document.getElementById("batchTt").checked) platforms.push("tiktok");
    if (document.getElementById("batchKw").checked) platforms.push("kwai");
    if (!platforms.length) { alert("Selecione pelo menos uma plataforma."); return; }

    const fooocusUrl = document.getElementById("fooocusUrl").value.trim();
    const fooocusPerf = document.getElementById("fooocusPerf").value;
    if (fooocusUrl) {
      await fetch("/api/fooocus/save", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({url: fooocusUrl, performance: fooocusPerf})
      });
    }

    const payload = {
      profile_id: activeProfileId,
      start_date: document.getElementById("batchStartDate").value,
      days: parseInt(document.getElementById("batchDays").value, 10) || 7,
      daily_times: document.getElementById("batchTimes").value,
      style: document.getElementById("batchStyle").value,
      duration: parseInt(document.getElementById("batchDuration").value, 10) || 72,
      visual_shots_per_scene: parseInt(document.getElementById("batchShots").value, 10) || 2,
      music: document.getElementById("batchMusic").checked,
      schedule_youtube_now: document.getElementById("batchYtNative").checked,
      platforms,
      fooocus_url: fooocusUrl,
      fooocus_performance: fooocusPerf
    };

    const res = await fetch("/api/batch/start", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(payload)
    });
    const data = await res.json();
    if (!res.ok) { alert(data.error || "Não foi possível iniciar o lote."); return; }
    pollBatchStatus();
  }

  async function cancelWeeklyBatch() {
    if (!confirm("Cancelar o lote após terminar o vídeo em andamento?")) return;
    await fetch("/api/batch/cancel", {method: "POST"});
    pollBatchStatus();
  }

  let wasBatchRunning = false;
  async function pollBatchStatus() {
    const st = await (await fetch("/api/batch/status")).json();
    document.getElementById("batchBar").style.width = (st.overall_pct || 0) + "%";
    document.getElementById("batchStatus").textContent = st.status_text || "";
    const logEl = document.getElementById("batchLogs");
    const txt = (st.logs || []).join("\\n");
    if (txt && logEl.textContent !== txt) {
      logEl.textContent = txt;
      logEl.scrollTop = logEl.scrollHeight;
    }
    document.getElementById("batchStartBtn").disabled = !!st.running;
    document.getElementById("batchCancelBtn").style.display = st.running ? "inline-block" : "none";

    const doneBox = document.getElementById("batchDoneList");
    const done = st.completed || [];
    const failed = st.failed || [];
    if (done.length || failed.length) {
      doneBox.innerHTML =
        done.map(d => `<div class="list-item"><div><strong>✅ ${d.title}</strong> (${d.bible_reference || d.style}) · ${d.duration}s · ${d.voice}</div><div><span class="badge b-ok">🕒 ${d.scheduled_at.replace("T", " ")}</span>${d.youtube_scheduled ? '<span class="badge b-ok">YouTube agendado</span>' : ''}</div></div>`).join("") +
        failed.map(f => `<div class="list-item"><div><strong>❌ Vídeo #${f.index} (${f.scheduled_at.replace("T", " ")})</strong></div><div style="font-size:12px;color:var(--err);">${f.error}</div></div>`).join("");
    }
    if (wasBatchRunning && !st.running) {
      loadVideos();
      loadAgenda();
    }
    wasBatchRunning = !!st.running;
  }

  // Inicialização + atualização contínua (detecta automaticamente Perfis, Piloto e Lote Semanal!)
  const defDt = new Date(Date.now() + 60 * 60000);
  document.getElementById("schedDate").value = new Date(defDt.getTime() - defDt.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  const tomorrow = new Date(Date.now() + 24 * 3600000);
  document.getElementById("batchStartDate").value = new Date(tomorrow.getTime() - tomorrow.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
  loadProfiles().then(() => {
    loadVideos();
    loadFooocusConfig();
    pollStatus();
    pollBatchStatus();
    loadAccounts();
  });
  setInterval(() => { pollStatus(); pollBatchStatus(); }, 2500);
</script>
</body>
</html>
"""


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
        start = 0
        end = file_size - 1
        status = HTTPStatus.OK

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
            self._send_html(HTML_PAGE)
            return

        if path == "/api/profiles":
            self._send_json(
                {
                    "profiles": [p.to_dict() for p in list_profiles()],
                    "templates": NICHE_TEMPLATES,
                    "music_moods": MUSIC_MOODS,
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
                self._send_html(
                    f"<h2>Erro ao conectar TikTok</h2><p>{err or 'Código não recebido.'}</p>",
                    status=400,
                )
                return
            try:
                prof = get_profile(profile_id)
                info = complete_tiktok_oauth(code, state, credentials_dir=prof.credentials_dir)
                self._send_html(
                    f"<body style='font-family:sans-serif;background:#12100e;color:#f5f1eb;padding:32px'>"
                    f"<h2 style='color:#ffd447'>TikTok conectado com sucesso!</h2>"
                    f"<p>Conta: <strong>{info.get('display_name', 'TikTok')}</strong></p>"
                    f"<p>Você já pode fechar esta aba e voltar ao AutoVideo AI Studio.</p></body>"
                )
            except Exception as exc:
                self._send_html(f"<h2>Falha ao concluir login TikTok</h2><p>{exc}</p>", status=500)
            return

        if path == "/api/agenda":
            self._send_json(list_agenda(profile_id=profile_id))
            return

        if path == "/api/autopilot":
            self._send_json(get_autopilot_config(profile_id=profile_id))
            return

        if path == "/api/fooocus":
            cfg = AppConfig.from_env(ROOT_DIR / ".env")
            self._send_json(
                {
                    "fooocus_api_url": cfg.fooocus_api_url,
                    "fooocus_performance": cfg.fooocus_performance,
                }
            )
            return

        if path == "/api/batch/status":
            self._send_json(BATCH_JOB.snapshot())
            return

        if path.startswith("/profile-output/"):
            rest = path[len("/profile-output/") :]
            parts = rest.split("/", 1)
            if len(parts) == 2:
                pid = urllib.parse.unquote(parts[0])
                rel = urllib.parse.unquote(parts[1])
                prof = get_profile(pid)
                out_root = prof.output_dir.resolve()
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
                created = create_profile(payload)
                self._send_json(created.to_dict())
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if self.path == "/api/profiles/update":
            try:
                pid = str(payload.get("id") or profile_id).strip()
                updated = update_profile(pid, payload)
                self._send_json(updated.to_dict())
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if self.path == "/api/profiles/delete":
            try:
                pid = str(payload.get("id") or "").strip()
                ok = delete_profile(pid)
                self._send_json({"ok": ok})
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if self.path == "/api/generate":
            prof = get_profile(profile_id)
            has_source = bool(str(payload.get("source_text") or "").strip())
            topic_label = payload.get("topic") or (
                f"Resumo de história ({prof.name})" if has_source else f"História inédita ({prof.name})"
            )
            if not JOB.start(topic_label):
                self._send_json({"error": "Já existe uma geração em andamento."}, status=409)
                return
            threading.Thread(target=_run_generation_thread, args=(payload,), daemon=True).start()
            self._send_json({"ok": True})
            return

        if self.path == "/api/open-folder":
            folder = str(payload.get("folder") or "").strip()
            prof = get_profile(profile_id)
            out_root = prof.output_dir.resolve()
            target = (out_root / folder / "video_final.mp4").resolve()
            if os.name == "nt" and target.exists() and str(target).startswith(str(out_root)):
                subprocess.Popen(["explorer", f"/select,{target}"])
            self._send_json({"ok": True})
            return

        if self.path == "/api/videos/delete":
            try:
                res = _delete_video_folder(str(payload.get("folder") or ""), profile_id=profile_id)
                self._send_json(res)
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
            ok = delete_schedule_item(str(payload.get("id") or ""), profile_id=profile_id)
            self._send_json({"ok": ok})
            return

        if self.path == "/api/agenda/publish-now":
            item_id = str(payload.get("id") or "")
            threading.Thread(
                target=publish_schedule_item,
                kwargs={
                    "item_id": item_id,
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
            item_id = str(payload.get("id") or "")
            platform = str(payload.get("platform") or "").strip().lower()
            threading.Thread(
                target=publish_schedule_item,
                kwargs={
                    "item_id": item_id,
                    "force_now": True,
                    "on_log": JOB.log_only,
                    "on_progress": JOB.progress,
                    "on_state_change": JOB.set_external_running,
                    "profile_id": profile_id,
                    "only_platform": platform,
                },
                daemon=True,
            ).start()
            self._send_json({"ok": True})
            return

        if self.path == "/api/agenda/mark-platform-ok":
            try:
                updated = mark_platform_done(
                    item_id=str(payload.get("id") or ""),
                    platform=str(payload.get("platform") or ""),
                    note=str(payload.get("note") or "Agendado manualmente"),
                    profile_id=profile_id,
                )
                self._send_json(updated)
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if self.path == "/api/accounts/youtube/connect":
            try:
                prof = get_profile(profile_id)
                info = authorize_youtube(credentials_dir=prof.credentials_dir)
                self._send_json(info)
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if self.path == "/api/accounts/youtube/disconnect":
            prof = get_profile(profile_id)
            disconnect_youtube(credentials_dir=prof.credentials_dir)
            self._send_json({"ok": True})
            return

        if self.path == "/api/accounts/tiktok/complete-url":
            try:
                prof = get_profile(profile_id)
                info = complete_tiktok_oauth_from_url(
                    str(payload.get("url") or ""), credentials_dir=prof.credentials_dir
                )
                self._send_json({"ok": True, "display_name": info.get("display_name", "Conta TikTok")})
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if self.path == "/api/accounts/tiktok/disconnect":
            prof = get_profile(profile_id)
            disconnect_tiktok(credentials_dir=prof.credentials_dir)
            self._send_json({"ok": True})
            return

        if self.path == "/api/fooocus/save":
            try:
                saved = update_env_fooocus_settings(
                    ROOT_DIR / ".env",
                    str(payload.get("url") or ""),
                    str(payload.get("performance") or "Speed"),
                )
                self._send_json(saved)
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if self.path == "/api/fooocus/test":
            try:
                res = test_fooocus_connection(str(payload.get("url") or ""))
                self._send_json(res)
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

        self.send_error(HTTPStatus.NOT_FOUND)


def main() -> None:
    url = f"http://{HOST}:{PORT}"
    SCHEDULER.start()
    server = ThreadingHTTPServer((HOST, PORT), StudioHandler)
    print(f"AutoVideo Bíblico AI rodando em {url}")
    print("Piloto automático e agendador ativos em segundo plano.")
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
