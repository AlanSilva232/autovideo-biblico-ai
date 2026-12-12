from __future__ import annotations

import asyncio
import json
import inspect
import math
import re
import struct
import wave
from pathlib import Path

try:
    import edge_tts
except ModuleNotFoundError:  # importável para testes/checkpoint sem dependências
    edge_tts = None  # type: ignore[assignment]

from src.config import AppConfig
from src.models import Scene, SceneAudio, WordTiming


TICKS_PER_SECOND = 10_000_000.0


def _estimate_word_timings(text: str, total_duration: float) -> list[WordTiming]:
    """Fallback caso a voz não retorne eventos WordBoundary: distribui timestamps proporcionalmente."""
    raw_words = [w for w in re.split(r"\s+", text.strip()) if w]
    if not raw_words or total_duration <= 0:
        return []

    weights: list[float] = []
    for word in raw_words:
        base = max(len(re.sub(r"[^\wÀ-ÿ]", "", word)), 2)
        pause = 1.6 if word.endswith((".", "!", "?")) else (0.9 if word.endswith((",", ";", ":")) else 0.0)
        weights.append(base + pause)

    total_weight = sum(weights) or 1.0
    cursor = 0.0
    timings: list[WordTiming] = []
    for word, weight in zip(raw_words, weights):
        dur = (weight / total_weight) * total_duration
        end = min(total_duration, cursor + dur)
        timings.append(WordTiming(word=word, start=cursor, end=max(end, cursor + 0.05)))
        cursor = end

    return timings


def _measure_audio_duration(audio_path: Path) -> float:
    from moviepy import AudioFileClip

    with AudioFileClip(str(audio_path)) as clip:
        return float(clip.duration or 0.0)


def _timings_path(audio_dir: Path, scene_index: int) -> Path:
    return audio_dir / f"scene_{scene_index:02d}.json"


def _persist_scene_audio(audio_dir: Path, scene_audio: SceneAudio) -> None:
    """Persiste duração + timings para retomada sem regenerar a voz."""
    audio_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "scene_index": scene_audio.scene_index,
        "audio_file": scene_audio.audio_path.name,
        "duration": scene_audio.duration,
        "words": [
            {"word": w.word, "start": w.start, "end": w.end} for w in scene_audio.words
        ],
    }
    _timings_path(audio_dir, scene_audio.scene_index).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def load_existing_scene_audio(audio_dir: Path, scene_index: int) -> SceneAudio | None:
    """Carrega áudio+timings já gerados; None se faltar ou estiver inválido."""
    timings = _timings_path(audio_dir, scene_index)
    if not timings.is_file():
        return None
    try:
        data = json.loads(timings.read_text(encoding="utf-8"))
        audio_path = audio_dir / str(data.get("audio_file") or f"scene_{scene_index:02d}.mp3")
        if not audio_path.is_file() or audio_path.stat().st_size <= 0:
            return None
        duration = float(data.get("duration") or 0.0)
        if duration <= 0:
            return None
        words = [
            WordTiming(word=str(w["word"]), start=float(w["start"]), end=float(w["end"]))
            for w in (data.get("words") or [])
            if isinstance(w, dict) and w.get("word")
        ]
        return SceneAudio(
            scene_index=scene_index,
            audio_path=audio_path,
            duration=duration,
            words=words,
        )
    except Exception:
        return None


async def _synthesize_scene_edge_tts(
    scene: Scene,
    output_path: Path,
    config: AppConfig,
) -> SceneAudio:
    if edge_tts is None:
        raise RuntimeError("edge-tts não instalado; instale requirements.txt para gerar narração.")
    kwargs: dict[str, str] = {
        "voice": config.tts_voice,
        "rate": config.tts_rate,
        "pitch": config.tts_pitch,
    }
    # edge-tts >= 7 exige boundary="WordBoundary" para timestamps palavra por palavra
    if "boundary" in inspect.signature(edge_tts.Communicate.__init__).parameters:
        kwargs["boundary"] = "WordBoundary"

    communicator = edge_tts.Communicate(scene.narration, **kwargs)
    words: list[WordTiming] = []

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "wb") as audio_file:
        async for chunk in communicator.stream():
            chunk_type = chunk.get("type")
            if chunk_type == "audio":
                audio_file.write(chunk["data"])
            elif chunk_type == "WordBoundary":
                start = float(chunk["offset"]) / TICKS_PER_SECOND
                dur = float(chunk["duration"]) / TICKS_PER_SECOND
                text = str(chunk.get("text", "")).strip()
                if text:
                    words.append(
                        WordTiming(
                            word=text,
                            start=start,
                            end=max(start + dur, start + 0.05),
                        )
                    )

    duration = _measure_audio_duration(output_path)
    if duration <= 0 and words:
        duration = words[-1].end + 0.15

    if not words:
        words = _estimate_word_timings(scene.narration, duration)

    return SceneAudio(
        scene_index=scene.index,
        audio_path=output_path,
        duration=duration,
        words=words,
    )


def _generate_offline_fallback_audio(scene: Scene, output_path: Path) -> SceneAudio:
    """Gera um áudio WAV suave de fallback caso esteja 100% sem internet (útil para testes)."""
    word_count = max(len(scene.narration.split()), 4)
    duration = max(2.2, word_count * 0.34)
    sample_rate = 22050
    num_samples = int(sample_rate * duration)

    output_path = output_path.with_suffix(".wav")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(output_path), "w") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sample_rate)
        frames = bytearray()
        base_freq = 220.0 + (scene.index * 35.0)
        for i in range(num_samples):
            t = i / sample_rate
            envelope = min(1.0, t * 8.0) * min(1.0, (duration - t) * 8.0)
            sample = int(2800 * envelope * math.sin(2.0 * math.pi * base_freq * t))
            frames.extend(struct.pack("<h", sample))
        wav_file.writeframes(bytes(frames))

    words = _estimate_word_timings(scene.narration, duration)
    return SceneAudio(
        scene_index=scene.index,
        audio_path=output_path,
        duration=duration,
        words=words,
    )



def generate_narration(
    scenes: list[Scene],
    work_dir: Path,
    config: AppConfig,
    offline_fallback: bool = False,
    force: bool = False,
) -> list[SceneAudio]:
    """Gera a narração de cada cena, reaproveitando áudio+timings existentes.

    Retomada: se ``audio/scene_XX.mp3`` (ou .wav offline) e o sidecar
    ``audio/scene_XX.json`` já existirem, a cena não é regenerada.
    Use force=True para refazer todas.
    """
    audio_dir = work_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)

    results_by_index: dict[int, SceneAudio] = {}
    pending: list[Scene] = []
    for scene in scenes:
        existing = None if force else load_existing_scene_audio(audio_dir, scene.index)
        if existing is not None:
            results_by_index[scene.index] = existing
        else:
            pending.append(scene)

    if offline_fallback:
        for scene in pending:
            audio = _generate_offline_fallback_audio(scene, audio_dir / f"scene_{scene.index:02d}.mp3")
            _persist_scene_audio(audio_dir, audio)
            results_by_index[scene.index] = audio
        return [results_by_index[scene.index] for scene in scenes]

    async def _run_pending() -> None:
        for scene in pending:
            out_path = audio_dir / f"scene_{scene.index:02d}.mp3"
            try:
                scene_audio = await _synthesize_scene_edge_tts(scene, out_path, config)
            except Exception as exc:
                raise RuntimeError(
                    f"Erro ao gerar áudio da cena {scene.index} via Edge-TTS: {exc}"
                ) from exc
            _persist_scene_audio(audio_dir, scene_audio)
            results_by_index[scene.index] = scene_audio

    if pending:
        asyncio.run(_run_pending())
    return [results_by_index[scene.index] for scene in scenes]
