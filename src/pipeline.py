from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

from src.config import AppConfig
from src.models import SceneAsset, SceneAudio, VideoScript
from src.script_generator import generate_script, pick_next_biblical_topic, record_topic_history
from src.styles import get_visual_style
from src.tts_generator import generate_narration
from src.video_composer import compose_video
from src.visual_generator import generate_visuals


ProgressCallback = Callable[[int, str], None]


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


def _slugify(text: str, max_len: int = 40) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", text.lower()).strip("-")
    return (slug[:max_len] or "historia-biblica").strip("-")


def run_video_pipeline(
    topic: str | None,
    config: AppConfig,
    demo: bool = False,
    offline: bool = False,
    on_progress: ProgressCallback | None = None,
) -> PipelineResult:
    """Executa o pipeline completo de ponta a ponta (roteiro -> voz -> imagens -> trilha + render MP4)."""
    def emit(pct: int, msg: str) -> None:
        if on_progress:
            on_progress(pct, msg)

    history_path = config.output_dir / "historico.json"
    clean_topic = (topic or "").strip()
    if not clean_topic:
        clean_topic = (
            "Benaia enfrentando um leão dentro de uma cova em um dia de neve (2 Samuel 23:20)"
            if (demo or offline)
            else pick_next_biblical_topic(history_path, config=config)
        )

    style_preset = get_visual_style(config.visual_style)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    project_dir = config.output_dir / f"{timestamp}_{_slugify(clean_topic)}"
    project_dir.mkdir(parents=True, exist_ok=True)

    emit(5, f"Iniciando história: {clean_topic} (estilo: {style_preset.label})")

    # 1. Roteiro bíblico em 6 cenas (~72s)
    emit(10, "1/4 Escrevendo roteiro bíblico em 6 cenas com IA...")
    script, llm_used = generate_script(
        topic=clean_topic,
        config=config,
        demo=(demo or offline),
    )

    script_json_path = project_dir / "script.json"
    script_json_path.write_text(
        json.dumps(
            {
                "topic": script.topic,
                "title": script.title,
                "bible_reference": script.bible_reference,
                "character_anchor": script.character_anchor,
                "narrative_angle": script.narrative_angle,
                "style": style_preset.key,
                "description": script.description,
                "hashtags": script.hashtags,
                "visual_style": script.visual_style,
                "scenes": [
                    {
                        "index": s.index,
                        "narration": s.narration,
                        "image_prompt": s.image_prompt,
                        "stock_query": s.stock_query,
                    }
                    for s in script.scenes
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    ref_part = f" — {script.bible_reference}" if script.bible_reference else ""
    emit(22, f"Roteiro pronto via {llm_used}: {script.title}{ref_part} ({len(script.scenes)} cenas)")

    # 2. Narração neural em PT-BR + timestamps palavra por palavra
    emit(28, f"2/4 Gerando narração solene ({config.tts_voice}) e sincronia palavra por palavra...")
    scene_audios = generate_narration(
        scenes=script.scenes,
        work_dir=project_dir,
        config=config,
        offline_fallback=offline,
    )
    total_audio_dur = sum(a.duration for a in scene_audios)
    total_words = sum(len(a.words) for a in scene_audios)
    emit(40, f"Narração pronta: {total_audio_dur:.1f}s de voz, {total_words} palavras sincronizadas")

    # 3. Imagens 9:16 em cascata automática
    emit(45, "3/4 Gerando imagens bíblicas em alta definição...")
    scene_count = max(len(script.scenes), 1)
    done_counter = {"n": 0}

    def visual_status(msg: str) -> None:
        if "gerando imagem" in msg.lower():
            done_counter["n"] = min(scene_count, done_counter["n"] + 1)
        pct = 45 + int((done_counter["n"] / scene_count) * 28)
        emit(min(74, pct), msg)

    scene_assets = generate_visuals(
        scenes=script.scenes,
        work_dir=project_dir,
        config=config,
        offline_fallback=offline,
        on_status=visual_status,
    )

    # 4. Composição final com trilha sonora instrumental, animações e legendas dinâmicas
    music_note = "com trilha sonora instrumental" if config.music_enabled else "sem trilha de fundo"
    emit(78, f"4/4 Renderizando vídeo 1080x1920 ({music_note}, animações e legendas douradas)...")
    final_video_path = project_dir / "video_final.mp4"
    srt_path = project_dir / "legendas.srt"

    def render_progress(render_pct: int, msg: str) -> None:
        mapped = 78 + int((render_pct / 100.0) * 21)
        emit(min(99, mapped), f"4/4 {msg}")

    compose_video(
        scene_assets=scene_assets,
        scene_audios=scene_audios,
        output_video_path=final_video_path,
        srt_output_path=srt_path,
        config=config,
        bible_reference=script.bible_reference,
        on_render_progress=render_progress,
    )

    # Registra no histórico para evitar repetição no modo 1-clique
    if not offline:
        record_topic_history(
            history_path=history_path,
            topic=clean_topic,
            title=script.title,
            bible_reference=script.bible_reference,
            style=style_preset.key,
            video_path=final_video_path.resolve(),
        )

    approx_final_dur = total_audio_dur + (len(scene_audios) - 1) * config.scene_pause_seconds + (
        1.6 if config.music_enabled else 0.55
    )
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
