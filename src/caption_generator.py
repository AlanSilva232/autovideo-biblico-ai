from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from src.config import AppConfig
from src.models import CaptionChunk, SceneAudio, WordTiming


@dataclass
class CaptionOverlay:
    image_rgba: np.ndarray
    start: float
    end: float


def _hex_to_rgba(hex_color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    cleaned = hex_color.lstrip("#")
    if len(cleaned) != 6:
        return (255, 255, 255, alpha)
    return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16), alpha)


def _find_bold_font_path() -> str | None:
    """Encontra uma fonte negrito limpa com suporte total a acentos em PT-BR."""
    candidates = [
        # Windows
        r"C:\Windows\Fonts\segoeuib.ttf",
        r"C:\Windows\Fonts\arialbd.ttf",
        r"C:\Windows\Fonts\calibrib.ttf",
        r"C:\Windows\Fonts\verdanab.ttf",
        r"C:\Windows\Fonts\impact.ttf",
        # Linux
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        # macOS
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/Library/Fonts/Arial Bold.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            return path
    return None


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    font_path = _find_bold_font_path()
    if font_path:
        try:
            return ImageFont.truetype(font_path, size=size)
        except OSError:
            pass
    return ImageFont.load_default()


def build_global_word_timings(scene_audios: list[SceneAudio]) -> list[WordTiming]:
    """Desloca os timestamps de cada cena para a linha do tempo global do vídeo."""
    timeline: list[WordTiming] = []
    offset = 0.0
    for sa in scene_audios:
        for wt in sa.words:
            timeline.append(
                WordTiming(
                    word=wt.word,
                    start=offset + wt.start,
                    end=offset + wt.end,
                )
            )
        offset += sa.duration
    return timeline


def group_words_into_chunks(
    words: list[WordTiming],
    max_words: int = 3,
    max_chars: int = 22,
) -> list[CaptionChunk]:
    """Agrupa palavras em blocos curtos estilo Shorts/Reels/TikTok."""
    if not words:
        return []

    chunks: list[CaptionChunk] = []
    buffer: list[WordTiming] = []

    def flush() -> None:
        nonlocal buffer
        if not buffer:
            return
        chunks.append(
            CaptionChunk(
                words=list(buffer),
                start=buffer[0].start,
                end=buffer[-1].end,
            )
        )
        buffer = []

    for wt in words:
        projected_len = sum(len(w.word) for w in buffer) + len(buffer) + len(wt.word)
        if buffer and (len(buffer) >= max_words or projected_len > max_chars):
            flush()
        buffer.append(wt)
        if wt.word.endswith((".", "!", "?", ";")):
            flush()

    flush()
    return chunks


def _format_srt_time(seconds: float) -> str:
    ms_total = max(0, int(round(seconds * 1000)))
    hours, rem = divmod(ms_total, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def export_srt(chunks: list[CaptionChunk], output_path: Path) -> Path:
    """Exporta arquivo .srt padrão caso o usuário queira reutilizar no YouTube/editor."""
    lines: list[str] = []
    for idx, chunk in enumerate(chunks, start=1):
        text = " ".join(w.word for w in chunk.words)
        lines.append(f"{idx}")
        lines.append(f"{_format_srt_time(chunk.start)} --> {_format_srt_time(chunk.end)}")
        lines.append(text)
        lines.append("")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(lines), encoding="utf-8")
    return output_path


def _render_chunk_frame(
    words_text: list[str],
    active_index: int,
    config: AppConfig,
) -> np.ndarray:
    """Renderiza uma faixa RGBA transparente com destaque dinâmico na palavra falada."""
    canvas_w = config.video_width
    canvas_h = 300
    max_text_width = int(canvas_w * 0.88)

    base_size = config.caption_font_size
    highlight_size = int(round(base_size * 1.12))

    # Ajusta dinamicamente o tamanho da fonte se o bloco for largo demais
    for scale in (1.0, 0.9, 0.82, 0.74):
        normal_font = _load_font(int(base_size * scale))
        active_font = _load_font(int(highlight_size * scale))
        space_w = int(22 * scale)
        stroke_w = max(5, int(8 * scale))

        probe = Image.new("RGBA", (10, 10), (0, 0, 0, 0))
        pdraw = ImageDraw.Draw(probe)

        metrics: list[tuple[str, ImageFont.FreeTypeFont | ImageFont.ImageFont, int, int, int]] = []
        total_w = 0
        for i, raw_word in enumerate(words_text):
            word = raw_word.upper()
            font = active_font if i == active_index else normal_font
            bbox = pdraw.textbbox((0, 0), word, font=font, stroke_width=stroke_w)
            w = bbox[2] - bbox[0]
            h = bbox[3] - bbox[1]
            metrics.append((word, font, w, h, bbox[1]))
            total_w += w + (space_w if i < len(words_text) - 1 else 0)

        if total_w <= max_text_width or scale == 0.74:
            break

    img = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    text_rgba = _hex_to_rgba(config.caption_text_color)
    highlight_rgba = _hex_to_rgba(config.caption_highlight_color)
    stroke_rgba = _hex_to_rgba(config.caption_stroke_color)
    shadow_rgba = (0, 0, 0, 185)
    pill_rgba = (12, 12, 18, 175)

    cursor_x = (canvas_w - total_w) // 2
    center_y = canvas_h // 2

    # Pílula sutil semitransparente atrás do bloco inteiro para leitura imediata
    max_h = max(m[3] for m in metrics) if metrics else 60
    pad_x, pad_y = 32, 22
    pill_box = [
        max(16, cursor_x - pad_x),
        max(10, center_y - max_h // 2 - pad_y),
        min(canvas_w - 16, cursor_x + total_w + pad_x),
        min(canvas_h - 10, center_y + max_h // 2 + pad_y),
    ]
    draw.rounded_rectangle(pill_box, radius=26, fill=pill_rgba)

    for i, (word, font, w, h, top_offset) in enumerate(metrics):
        y = center_y - (h // 2) - top_offset
        fill = highlight_rgba if i == active_index else text_rgba

        # Sombra projetada suave
        draw.text(
            (cursor_x + 4, y + 6),
            word,
            font=font,
            fill=shadow_rgba,
            stroke_width=stroke_w,
            stroke_fill=shadow_rgba,
        )
        # Texto principal com borda forte
        draw.text(
            (cursor_x, y),
            word,
            font=font,
            fill=fill,
            stroke_width=stroke_w,
            stroke_fill=stroke_rgba,
        )
        cursor_x += w + space_w

    return np.array(img)


def build_dynamic_caption_overlays(
    scene_audios: list[SceneAudio],
    config: AppConfig,
    srt_output_path: Path | None = None,
) -> tuple[list[CaptionOverlay], list[CaptionChunk]]:
    """Cria os overlays RGBA sincronizados palavra por palavra com destaque dinâmico."""
    timeline = build_global_word_timings(scene_audios)
    chunks = group_words_into_chunks(
        timeline,
        max_words=config.caption_words_per_chunk,
    )

    if srt_output_path is not None:
        export_srt(chunks, srt_output_path)

    overlays: list[CaptionOverlay] = []
    for chunk in chunks:
        words_text = [w.word for w in chunk.words]
        for idx, wt in enumerate(chunk.words):
            start = wt.start
            # Elimina pequenas piscadas entre palavras consecutivas do mesmo bloco
            if idx + 1 < len(chunk.words):
                next_start = chunk.words[idx + 1].start
                end = next_start if (next_start - wt.end) <= 0.18 else wt.end
            else:
                end = wt.end + 0.06

            if end <= start:
                end = start + 0.06

            frame = _render_chunk_frame(words_text, idx, config)
            overlays.append(CaptionOverlay(image_rgba=frame, start=start, end=end))

    return overlays, chunks
