from __future__ import annotations

import json
import os
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from src.config import AppConfig
from src.models import Scene, SceneAsset, SceneAudio, VideoScript
from src.script_generator import generate_script, pick_next_biblical_topic, record_topic_history
from src.styles import get_visual_style
from src.visual_generator import MissingVisualsError, collect_existing_visuals, generate_visuals


ProgressCallback = Callable[[int, str], None]

STATE_FILENAME = "state.json"
SCRIPT_FILENAME = "script.json"


@dataclass
class PipelineResult:
    project_dir: Path
    video_path: Path
    srt_path: Path
    script_json_path: Path
    script: VideoScript
    llm_used: str
    scene_audios: list[SceneAudio]
    scene_assets: list[SceneAsset]
    duration_seconds: float
    total_words: int


def _slugify(text: str, max_len: int = 48) -> str:
    nfkd = unicodedata.normalize("NFKD", (text or "").strip().lower())
    ascii_text = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")
    return (slug[:max_len] or "historia").strip("-")


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def load_state(project_dir: Path) -> dict[str, Any]:
    path = project_dir / STATE_FILENAME
    if not path.is_file():
        return {"stages": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("stages", {})
            return data
    except Exception:
        pass
    return {"stages": {}}


def update_state(project_dir: Path, stage: str, status: str, **details: Any) -> dict[str, Any]:
    """Checkpoint por etapa em state.json (escrita atômica)."""
    state = load_state(project_dir)
    stages = state.setdefault("stages", {})
    entry = dict(stages.get(stage) or {})
    entry.update(details)
    entry["status"] = status
    entry["updated_at"] = _now_iso()
    stages[stage] = entry
    state["updated_at"] = _now_iso()
    _atomic_write_json(project_dir / STATE_FILENAME, state)
    return state


def script_to_dict(script: VideoScript, style_key: str = "") -> dict[str, Any]:
    return {
        "topic": script.topic,
        "title": script.title,
        "bible_reference": script.bible_reference,
        "character_anchor": script.character_anchor,
        "narrative_angle": script.narrative_angle,
        "style": style_key,
        "description": script.description,
        "hashtags": script.hashtags,
        "visual_style": script.visual_style,
        "scenes": [
            {
                "index": s.index,
                "narration": s.narration,
                "image_prompt": s.image_prompt,
                "stock_query": s.stock_query,
                "has_protagonist": bool(s.has_protagonist),
            }
            for s in script.scenes
        ],
    }


def load_script_json(path: Path) -> VideoScript | None:
    """Carrega script.json novo ou antigo; None se ausente/inválido."""
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        raw_scenes = [item for item in (data.get("scenes") or []) if isinstance(item, dict)]
        total_raw = len(raw_scenes)
        scenes = [
            Scene(
                index=int(item.get("index") or pos),
                narration=str(item.get("narration") or ""),
                image_prompt=str(item.get("image_prompt") or ""),
                stock_query=str(item.get("stock_query") or ""),
                has_protagonist=(
                    bool(item["has_protagonist"])
                    if "has_protagonist" in item and item["has_protagonist"] is not None
                    else (pos < total_raw if total_raw >= 6 else True)
                ),
            )
            for pos, item in enumerate(raw_scenes, start=1)
        ]
        if not scenes:
            return None
        return VideoScript(
            topic=str(data.get("topic") or ""),
            title=str(data.get("title") or ""),
            description=str(data.get("description") or ""),
            hashtags=[str(h) for h in (data.get("hashtags") or [])],
            visual_style=str(data.get("visual_style") or data.get("style") or ""),
            bible_reference=str(data.get("bible_reference") or ""),
            character_anchor=str(data.get("character_anchor") or ""),
            narrative_angle=str(data.get("narrative_angle") or ""),
            scenes=scenes,
        )
    except Exception:
        return None


def prepare_video_project(
    topic: str | None,
    config: AppConfig,
    project_dir: Path,
    demo: bool = False,
    offline: bool = False,
    force: bool = False,
    excluded_topics: list[str] | None = None,
    on_progress: ProgressCallback | None = None,
    source_text: str | None = None,
) -> tuple[VideoScript, str, Path]:
    """Etapa 1 retomável: garante script.json na pasta determinística.

    Se o roteiro já existir (e force=False), ele é reaproveitado sem chamar IA.
    Retorna (script, llm_used_ou_'existing', script_json_path).
    """

    def emit(pct: int, msg: str) -> None:
        if on_progress:
            on_progress(pct, msg)

    project_dir.mkdir(parents=True, exist_ok=True)
    script_json_path = project_dir / SCRIPT_FILENAME
    style_preset = get_visual_style(config.visual_style)

    if not force:
        existing = load_script_json(script_json_path)
        if existing is not None:
            update_state(
                project_dir,
                "script",
                "done",
                topic=existing.topic,
                title=existing.title,
                scenes=len(existing.scenes),
                reused=True,
            )
            emit(22, f"Roteiro existente reaproveitado: {existing.title} ({len(existing.scenes)} cenas)")
            return existing, "existing", script_json_path

    history_path = config.output_dir / "historico.json"
    clean_source = (source_text or "").strip()
    clean_topic = (topic or "").strip()
    if not clean_topic:
        if clean_source:
            first_line = clean_source.splitlines()[0].strip()
            clean_topic = first_line[:90] if first_line else "Resumo de História"
        else:
            clean_topic = (
                "Benaia enfrentando um leão dentro de uma cova em um dia de neve (2 Samuel 23:20)"
                if (demo or offline)
                else pick_next_biblical_topic(
                    history_path, config=config, excluded_topics=excluded_topics
                )
            )

    mode_label = "Resumindo história enviada" if clean_source else f"Iniciando história: {clean_topic}"
    emit(5, f"{mode_label} (estilo: {style_preset.label})")
    emit(10, "1/4 Escrevendo roteiro cinematográfico em 6 cenas com IA...")
    update_state(project_dir, "script", "running", topic=clean_topic)
    try:
        script, llm_used = generate_script(
            topic=clean_topic,
            config=config,
            demo=(demo or offline),
            source_text=clean_source or None,
        )
    except Exception as exc:
        update_state(project_dir, "script", "failed", topic=clean_topic, error=str(exc)[:300])
        raise

    _atomic_write_json(script_json_path, script_to_dict(script, style_preset.key))
    update_state(
        project_dir,
        "script",
        "done",
        topic=script.topic,
        title=script.title,
        bible_reference=script.bible_reference,
        scenes=len(script.scenes),
        llm_used=llm_used,
        reused=False,
    )
    ref_part = f" — {script.bible_reference}" if script.bible_reference else ""
    emit(22, f"Roteiro pronto via {llm_used}: {script.title}{ref_part} ({len(script.scenes)} cenas)")
    return script, llm_used, script_json_path


def run_video_pipeline(
    topic: str | None,
    config: AppConfig,
    demo: bool = False,
    offline: bool = False,
    on_progress: ProgressCallback | None = None,
    project_dir: Path | None = None,
    force: bool = False,
    force_script: bool | None = None,
    visual_mode: str = "cascade",
    excluded_topics: list[str] | None = None,
    source_text: str | None = None,
) -> PipelineResult:
    """Pipeline retomável: roteiro -> voz -> imagens -> render.

    Compatibilidade: sem project_dir, cria pasta nova com timestamp como antes.
    Com project_dir (lote semanal), reaproveita script.json, áudios+timings,
    imagens existentes e video_final.mp4 pronto. force=True refaz as etapas.
    visual_mode='existing-only' nunca chama IA de imagem (fluxo Fooocus/Colab):
    se faltar imagem, levanta MissingVisualsError sem renderizar.
    """
    if visual_mode not in ("cascade", "existing-only"):
        raise ValueError("visual_mode deve ser 'cascade' ou 'existing-only'.")

    def emit(pct: int, msg: str) -> None:
        if on_progress:
            on_progress(pct, msg)

    history_path = config.output_dir / "historico.json"
    style_preset = get_visual_style(config.visual_style)

    auto_created_dir = project_dir is None
    auto_timestamp = ""
    if project_dir is None:
        label = (topic or "").strip() or (
            (source_text or "").strip().splitlines()[0][:40] if (source_text or "").strip() else "historia"
        )
        auto_timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        project_dir = config.output_dir / f"{auto_timestamp}_{_slugify(label)}"
    project_dir = Path(project_dir)
    project_dir.mkdir(parents=True, exist_ok=True)

    script, llm_used, script_json_path = prepare_video_project(
        topic,
        config,
        project_dir,
        demo=demo,
        offline=offline,
        force=force if force_script is None else force_script,
        excluded_topics=excluded_topics,
        on_progress=on_progress,
        source_text=source_text,
    )
    clean_topic = script.topic or (topic or "").strip()

    # Se a pasta foi criada automaticamente (sem nome definido antes do roteiro),
    # renomeia usando o título real da história para facilitar identificar no Explorer!
    if auto_created_dir and script.title:
        desired_name = f"{auto_timestamp}_{_slugify(script.title)}"
        desired_dir = project_dir.parent / desired_name
        if desired_dir != project_dir and not desired_dir.exists():
            try:
                project_dir.rename(desired_dir)
                project_dir = desired_dir
                script_json_path = project_dir / SCRIPT_FILENAME
            except OSError:
                pass

    final_video_path = project_dir / "video_final.mp4"
    srt_path = project_dir / "legendas.srt"
    state = load_state(project_dir)

    # Render já pronto: retorna sem regenerar nada.
    if (
        not force
        and final_video_path.is_file()
        and final_video_path.stat().st_size > 0
        and (state.get("stages", {}).get("render", {}).get("status") == "done" or srt_path.exists())
    ):
        from src.tts_generator import load_existing_scene_audio

        scene_audios = [
            audio
            for scene in script.scenes
            if (audio := load_existing_scene_audio(project_dir / "audio", scene.index)) is not None
        ]
        scene_assets, _missing = collect_existing_visuals(
            script.scenes, project_dir, config, script.character_anchor
        )
        total_audio_dur = sum(a.duration for a in scene_audios)
        duration = float(
            state.get("stages", {}).get("render", {}).get("duration_seconds")
            or (
                total_audio_dur
                + max(0, len(scene_audios) - 1) * config.scene_pause_seconds
                + (1.6 if config.music_enabled else 0.55)
            )
        )
        if not offline and not state.get("history_recorded"):
            record_topic_history(
                history_path=history_path,
                topic=clean_topic,
                title=script.title,
                bible_reference=script.bible_reference,
                style=style_preset.key,
                video_path=final_video_path.resolve(),
            )
            state = load_state(project_dir)
            state["history_recorded"] = True
            _atomic_write_json(project_dir / STATE_FILENAME, state)
        emit(100, f"Vídeo já pronto reaproveitado: {final_video_path.name}")
        return PipelineResult(
            project_dir=project_dir,
            video_path=final_video_path,
            srt_path=srt_path,
            script_json_path=script_json_path,
            script=script,
            llm_used=llm_used,
            scene_audios=scene_audios,
            scene_assets=scene_assets,
            duration_seconds=duration,
            total_words=sum(len(a.words) for a in scene_audios),
        )

    # 2. Narração (reaproveita cenas com áudio+timings persistidos)
    from src.tts_generator import generate_narration

    emit(28, f"2/4 Gerando narração solene ({config.tts_voice}) e sincronia palavra por palavra...")
    update_state(project_dir, "audio", "running", voice=config.tts_voice)
    try:
        scene_audios = generate_narration(
            scenes=script.scenes,
            work_dir=project_dir,
            config=config,
            offline_fallback=offline,
            force=force,
        )
    except Exception as exc:
        update_state(project_dir, "audio", "failed", error=str(exc)[:300])
        raise
    total_audio_dur = sum(a.duration for a in scene_audios)
    total_words = sum(len(a.words) for a in scene_audios)
    update_state(
        project_dir,
        "audio",
        "done",
        scenes=len(scene_audios),
        duration_seconds=round(total_audio_dur, 2),
        words=total_words,
    )
    emit(40, f"Narração pronta: {total_audio_dur:.1f}s de voz, {total_words} palavras sincronizadas")

    # 3. Imagens: 6 cenas x VISUAL_SHOTS_PER_SCENE (padrão 2 = 12 imagens)
    shots_total = len(script.scenes) * max(1, int(config.visual_shots_per_scene or 2))
    emit(45, f"3/4 Preparando {shots_total} imagens cinematográficas (9:16)...")
    update_state(project_dir, "visuals", "running", expected=shots_total, mode=visual_mode)
    done_counter = {"n": 0}

    def visual_status(msg: str) -> None:
        if "gerando imagem" in msg.lower() or "reaproveitada" in msg.lower():
            done_counter["n"] = min(shots_total, done_counter["n"] + 1)
        pct = 45 + int((done_counter["n"] / max(shots_total, 1)) * 28)
        emit(min(74, pct), msg)

    try:
        scene_assets = generate_visuals(
            scenes=script.scenes,
            work_dir=project_dir,
            config=config,
            offline_fallback=offline,
            on_status=visual_status,
            character_anchor=script.character_anchor,
            force=force,
            only_existing=(visual_mode == "existing-only"),
        )
    except MissingVisualsError as exc:
        update_state(
            project_dir,
            "visuals",
            "waiting_images",
            expected=shots_total,
            missing=[shot.filename for shot in exc.missing],
        )
        raise
    except Exception as exc:
        update_state(project_dir, "visuals", "failed", error=str(exc)[:300])
        raise
    update_state(
        project_dir,
        "visuals",
        "done",
        expected=shots_total,
        ready=len(scene_assets),
        providers=sorted({a.provider for a in scene_assets}),
    )

    # 4. Render
    from src.video_composer import compose_video

    music_note = "com trilha sonora instrumental" if config.music_enabled else "sem trilha de fundo"
    emit(78, f"4/4 Renderizando vídeo 1080x1920 ({music_note}, animações e legendas douradas)...")
    update_state(project_dir, "render", "running")

    def render_progress(render_pct: int, msg: str) -> None:
        mapped = 78 + int((render_pct / 100.0) * 21)
        emit(min(99, mapped), f"4/4 {msg}")

    try:
        compose_video(
            scene_assets=scene_assets,
            scene_audios=scene_audios,
            output_video_path=final_video_path,
            srt_output_path=srt_path,
            config=config,
            bible_reference=script.bible_reference,
            on_render_progress=render_progress,
        )
    except Exception as exc:
        update_state(project_dir, "render", "failed", error=str(exc)[:300])
        raise

    approx_final_dur = total_audio_dur + (len(scene_audios) - 1) * config.scene_pause_seconds + (
        1.6 if config.music_enabled else 0.55
    )
    update_state(
        project_dir,
        "render",
        "done",
        video_file=final_video_path.name,
        duration_seconds=round(approx_final_dur, 2),
    )

    if not offline:
        state = load_state(project_dir)
        if force or not state.get("history_recorded"):
            record_topic_history(
                history_path=history_path,
                topic=clean_topic,
                title=script.title,
                bible_reference=script.bible_reference,
                style=style_preset.key,
                video_path=final_video_path.resolve(),
            )
            state = load_state(project_dir)
            state["history_recorded"] = True
            _atomic_write_json(project_dir / STATE_FILENAME, state)

    emit(100, f"Vídeo pronto! ({approx_final_dur:.1f}s) — {final_video_path.name}")
    return PipelineResult(
        project_dir=project_dir,
        video_path=final_video_path,
        srt_path=srt_path,
        script_json_path=script_json_path,
        script=script,
        llm_used=llm_used,
        scene_audios=scene_audios,
        scene_assets=scene_assets,
        duration_seconds=approx_final_dur,
        total_words=total_words,
    )
