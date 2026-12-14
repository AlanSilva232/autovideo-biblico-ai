from __future__ import annotations

from bisect import bisect_right
from pathlib import Path
from typing import Callable

import numpy as np
from moviepy import (
    AudioClip,
    AudioFileClip,
    CompositeAudioClip,
    VideoClip,
    VideoFileClip,
    concatenate_audioclips,
    concatenate_videoclips,
)
from PIL import Image, ImageDraw, ImageEnhance, ImageOps
from proglog import ProgressBarLogger

from src.caption_generator import CaptionOverlay, _load_font, build_dynamic_caption_overlays
from src.config import AppConfig
from src.models import SceneAsset, SceneAudio
from src.music_generator import prepare_background_music
from src.visual_slots import build_visual_slots


RenderProgressCallback = Callable[[int, str], None]


class _MoviePyRenderLogger(ProgressBarLogger):
    """Repassa o progresso real de frames do MoviePy/FFmpeg (0..100%) para o painel Web e CLI."""

    def __init__(self, on_render_progress: RenderProgressCallback | None = None) -> None:
        super().__init__()
        self._cb = on_render_progress
        self._last_pct = -1

    def bars_callback(self, bar, attr, value, old_value=None) -> None:
        if not self._cb or bar != "frame_index" or attr != "index":
            return
        total = self.bars[bar].get("total") or 0
        if total <= 0:
            return
        pct = min(100, max(0, int((value / total) * 100)))
        if pct >= self._last_pct + 4 or pct == 100:
            self._last_pct = pct
            self._cb(pct, f"Renderizando vídeo: {pct}% ({value}/{total} frames)")


def _hex_to_rgb(color: str, fallback: tuple[int, int, int] = (255, 212, 71)) -> tuple[int, int, int]:
    cleaned = (color or "").strip().lstrip("#")
    if len(cleaned) == 6:
        try:
            return int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16)
        except ValueError:
            pass
    return fallback


def _make_reference_badge(
    bible_reference: str,
    video_width: int,
    accent_hex: str = "#FFD447",
) -> tuple[np.ndarray, np.ndarray] | None:
    """Cria um selo discreto no topo (ex: DANIEL 6:16-23 ou ATLÂNTICO • 1872)."""
    ref = bible_reference.strip().upper()
    if not ref:
        return None

    r, g, b = _hex_to_rgb(accent_hex)
    badge_h = 110
    img = Image.new("RGBA", (video_width, badge_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    font = _load_font(38)

    bbox = draw.textbbox((0, 0), ref, font=font, stroke_width=2)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    pad_x, pad_y = 34, 16
    x1 = (video_width - tw) // 2 - pad_x
    y1 = (badge_h - th) // 2 - pad_y
    x2 = (video_width + tw) // 2 + pad_x
    y2 = (badge_h + th) // 2 + pad_y

    draw.rounded_rectangle(
        [x1, y1, x2, y2],
        radius=28,
        fill=(14, 11, 8, 165),
        outline=(r, g, b, 220),
        width=3,
    )
    tx = (video_width - tw) // 2
    ty = (badge_h - th) // 2 - bbox[1]
    draw.text((tx, ty), ref, font=font, fill=(r, g, b, 255), stroke_width=2, stroke_fill=(0, 0, 0, 210))

    rgba = np.array(img)
    alpha = rgba[:, :, 3:4].astype(np.float32) / 255.0
    fg_premul = rgba[:, :, :3].astype(np.float32) * alpha
    inv_alpha = 1.0 - alpha
    return fg_premul, inv_alpha


def _make_channel_watermark(channel_name: str, channel_handle: str, video_width: int) -> tuple[np.ndarray, np.ndarray] | None:
    """Cria uma marca d'água discreta e elegante do canal logo abaixo do selo bíblico no topo."""
    parts = [p.strip() for p in (channel_name, channel_handle) if p and p.strip()]
    if not parts:
        return None
    label = "  •  ".join(parts)

    wm_h = 46
    img = Image.new("RGBA", (video_width, wm_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    font = _load_font(24)

    bbox = draw.textbbox((0, 0), label, font=font, stroke_width=2)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    tx = (video_width - tw) // 2
    ty = (wm_h - th) // 2 - bbox[1]

    # Sombra delicada + texto dourado/branco translúcido (discreto, não distrai nem cobre rostos)
    draw.text((tx + 2, ty + 2), label, font=font, fill=(0, 0, 0, 130))
    draw.text(
        (tx, ty),
        label,
        font=font,
        fill=(255, 240, 200, 165),
        stroke_width=1,
        stroke_fill=(0, 0, 0, 145),
    )

    rgba = np.array(img)
    alpha = rgba[:, :, 3:4].astype(np.float32) / 255.0
    fg_premul = rgba[:, :, :3].astype(np.float32) * alpha
    inv_alpha = 1.0 - alpha
    return fg_premul, inv_alpha


def _add_cinematic_vignette(img: Image.Image) -> Image.Image:
    """Adiciona leve contraste cinematográfico e vinheta inferior para destacar as legendas."""
    enhanced = ImageEnhance.Contrast(img).enhance(1.06)
    enhanced = ImageEnhance.Color(enhanced).enhance(1.05)

    w, h = enhanced.size
    grad_h = int(h * 0.45)
    alpha_col = np.linspace(0, 165, grad_h, dtype=np.uint8)
    alpha_band = np.repeat(alpha_col[:, None], w, axis=1)

    overlay = np.zeros((h, w, 4), dtype=np.uint8)
    overlay[h - grad_h :, :, 3] = alpha_band

    base_rgba = enhanced.convert("RGBA")
    grad_img = Image.fromarray(overlay)
    return Image.alpha_composite(base_rgba, grad_img).convert("RGB")


def _fit_image_cover(image_path: Path, target_w: int, target_h: int) -> Image.Image:
    with Image.open(image_path) as raw:
        rgb = raw.convert("RGB")
        fitted = ImageOps.fit(
            rgb,
            (target_w, target_h),
            method=Image.Resampling.LANCZOS,
            centering=(0.5, 0.5),
        )
    return fitted


def _make_cinematic_motion_sampler(
    image_path: Path,
    duration: float,
    width: int,
    height: int,
    scene_index: int,
    shot_index: int = 1,
) -> Callable[[float], np.ndarray]:
    """
    Cria um amostrador rápido de frames com movimentos variados de câmera (zoom-in, pan,
    zoom-out, tilt), usando `Image.Resampling.BILINEAR` direto sobre o overscan pré-processado.
    """
    overscan = 1.22
    overscan_w = int(round(width * overscan))
    overscan_h = int(round(height * overscan))
    base_img = _add_cinematic_vignette(_fit_image_cover(image_path, overscan_w, overscan_h))

    motion_mode = ((scene_index - 1) * 2 + (shot_index - 1)) % 5
    inv_dur = 1.0 / max(duration, 0.001)

    def sample(t: float) -> np.ndarray:
        p = min(1.0, max(0.0, t * inv_dur))
        eased = 0.5 - 0.5 * np.cos(np.pi * p)

        if motion_mode == 0:
            scale = 1.00 + 0.18 * eased
            pan_x, pan_y = 0.5, 0.48
        elif motion_mode == 1:
            scale = 1.14 + 0.05 * eased
            pan_x = 0.16 + 0.68 * eased
            pan_y = 0.48
        elif motion_mode == 2:
            scale = 1.19 - 0.17 * eased
            pan_x, pan_y = 0.5, 0.50
        elif motion_mode == 3:
            scale = 1.15 + 0.05 * eased
            pan_x = 0.84 - 0.68 * eased
            pan_y = 0.60 - 0.20 * eased
        else:
            scale = 1.07 + 0.13 * eased
            pan_x = 0.5
            pan_y = 0.70 - 0.40 * eased

        crop_w = min(overscan_w, int(round(overscan_w / scale)))
        crop_h = min(overscan_h, int(round(overscan_h / scale)))
        max_left = max(0, overscan_w - crop_w)
        max_top = max(0, overscan_h - crop_h)
        left = int(round(max_left * pan_x))
        top = int(round(max_top * pan_y))

        cropped = base_img.crop((left, top, left + crop_w, top + crop_h))
        resized = cropped.resize((width, height), resample=Image.Resampling.BILINEAR)
        return np.asarray(resized, dtype=np.uint8)

    return sample


def _make_video_scene_sampler(
    video_path: Path,
    duration: float,
    width: int,
    height: int,
) -> tuple[Callable[[float], np.ndarray], list[VideoFileClip]]:
    """Ajusta um vídeo stock (Pexels) para 9:16 (center-crop) e retorna amostrador de frames."""
    source = VideoFileClip(str(video_path)).without_audio()
    opened_sources = [source]

    src_dur = float(source.duration or 0.0)
    if src_dur <= 0:
        raise RuntimeError(f"Vídeo inválido ou sem duração: {video_path}")

    if src_dur >= duration:
        clip = source.subclipped(0, duration)
    else:
        repeats = int(duration // src_dur) + 1
        tiled = concatenate_videoclips([source] * repeats, method="chain")
        clip = tiled.subclipped(0, duration)

    src_w, src_h = clip.size
    scale = max(width / src_w, height / src_h)
    new_w = int(round(src_w * scale))
    new_h = int(round(src_h * scale))
    clip = clip.resized((new_w, new_h))

    x1 = max(0, (new_w - width) // 2)
    y1 = max(0, (new_h - height) // 2)
    clip = clip.cropped(x1=x1, y1=y1, width=width, height=height)

    grad_h = int(height * 0.45)
    alpha_col = np.linspace(0.0, 0.56, grad_h, dtype=np.float32)[:, None, None]

    def sample(t: float) -> np.ndarray:
        frame = clip.get_frame(min(max(0.0, t), max(0.0, duration - 0.01))).copy()
        bottom = frame[height - grad_h :].astype(np.float32)
        frame[height - grad_h :] = (bottom * (1.0 - alpha_col)).astype(np.uint8)
        return frame

    return sample, opened_sources


def _make_silence(duration: float, fps: int = 44100) -> AudioClip:
    return AudioClip(lambda t: np.zeros((len(t), 2)) if np.ndim(t) else np.zeros(2), duration=duration, fps=fps)


def _prepare_caption_layers(
    overlays: list[CaptionOverlay],
) -> tuple[list[float], list[tuple[float, float, np.ndarray, np.ndarray]]]:
    if not overlays:
        return [], []
    sorted_overlays = sorted(overlays, key=lambda o: o.start)
    starts = [o.start for o in sorted_overlays]
    prepared: list[tuple[float, float, np.ndarray, np.ndarray]] = []
    for ov in sorted_overlays:
        rgba = ov.image_rgba
        alpha = rgba[:, :, 3:4].astype(np.float32) / 255.0
        fg_premul = rgba[:, :, :3].astype(np.float32) * alpha
        inv_alpha = 1.0 - alpha
        prepared.append((ov.start, ov.end, fg_premul, inv_alpha))
    return starts, prepared


def compose_video(
    scene_assets: list[SceneAsset],
    scene_audios: list[SceneAudio],
    output_video_path: Path,
    srt_output_path: Path,
    config: AppConfig,
    bible_reference: str = "",
    on_render_progress: RenderProgressCallback | None = None,
) -> Path:
    """
    Monta o vídeo vertical 9:16 em pipeline direto (sem CompositeVideoClip pesado de máscaras):
    - Transições crossfade rápidas em NumPy apenas nos 0.35s de troca de cena
    - Selo bíblico e legendas dinâmicas aplicados in-place apenas nas faixas de pixels
    - Relatório de progresso real frame a frame via ProgressBarLogger
    """
    if not scene_audios:
        raise ValueError("Nenhum áudio de cena informado para compor o vídeo.")

    audio_segments: list[AudioClip] = []
    extra_sources: list[VideoFileClip] = []
    music_sources: list[AudioFileClip] = []

    crossfade_s = 0.35
    fade_in_s = 0.35
    fade_out_s = 0.90
    pause_s = max(0.0, config.scene_pause_seconds)
    end_hold_s = 1.6 if config.music_enabled else 0.55

    # Agrupa por cena e divide cada cena entre seus shots (12 imagens em
    # 6 cenas por padrão), sem mudar a timeline de voz/legendas.
    visual_slots, adjusted_audios, total_duration = build_visual_slots(
        scene_assets,
        scene_audios,
        scene_pause_seconds=pause_s,
        end_hold_seconds=end_hold_s,
    )

    # Cada entrada: (start_t, end_t, sampler_fn)
    scene_slots: list[tuple[float, float, Callable[[float], np.ndarray]]] = []

    try:
        # Áudio: um segmento por cena de narração (inalterado).
        for idx, sa in enumerate(scene_audios):
            is_last = idx == len(scene_audios) - 1
            audio_clip = AudioFileClip(str(sa.audio_path))
            audio_segments.append(audio_clip)
            if is_last:
                audio_segments.append(_make_silence(end_hold_s))
            elif pause_s > 0:
                audio_segments.append(_make_silence(pause_s))

        # Visual: um sampler por shot, com crossfade também entre subshots.
        for slot_pos, slot in enumerate(visual_slots):
            is_last_slot = slot_pos == len(visual_slots) - 1
            sampler_dur = slot.duration + (crossfade_s if not is_last_slot else 0.0)
            asset = slot.asset
            if asset.media_type == "video":
                sampler, srcs = _make_video_scene_sampler(
                    asset.media_path,
                    sampler_dur,
                    config.video_width,
                    config.video_height,
                )
                extra_sources.extend(srcs)
            else:
                sampler = _make_cinematic_motion_sampler(
                    asset.media_path,
                    sampler_dur,
                    config.video_width,
                    config.video_height,
                    asset.scene_index,
                    asset.shot_index,
                )
            scene_slots.append((slot.start, slot.end, sampler))

        timeline_cursor = total_duration
        slot_starts = [s[0] for s in scene_slots]

        overlays, _ = build_dynamic_caption_overlays(
            adjusted_audios,
            config=config,
            srt_output_path=srt_output_path,
        )
        cap_starts, cap_prepared = _prepare_caption_layers(overlays)
        show_badge = bool(getattr(config, "show_top_badge", True))
        badge = (
            _make_reference_badge(
                bible_reference,
                config.video_width,
                accent_hex=getattr(config, "caption_highlight_color", "#FFD447"),
            )
            if (show_badge and bible_reference)
            else None
        )
        show_wm = bool(getattr(config, "show_watermark", False))
        watermark = (
            _make_channel_watermark(config.channel_name, config.channel_handle, config.video_width)
            if show_wm
            else None
        )
        badge_y = 58
        watermark_y = 166 if badge is not None else 66
        caption_y = int(config.video_height * 0.66)

        def make_master_frame(t: float) -> np.ndarray:
            s_idx = max(0, min(len(scene_slots) - 1, bisect_right(slot_starts, t) - 1))
            s_start, _, sampler = scene_slots[s_idx]
            local_t = max(0.0, t - s_start)
            frame = sampler(local_t)

            # Crossfade ultrarrápido apenas durante os 0.35s iniciais de cenas 2..N
            if s_idx > 0 and local_t < crossfade_s:
                prev_start, _, prev_sampler = scene_slots[s_idx - 1]
                prev_frame = prev_sampler(max(0.0, t - prev_start))
                w = np.float32(local_t / crossfade_s)
                frame = (prev_frame * (1.0 - w) + frame * w).astype(np.uint8)
            else:
                frame = frame.copy()

            # Fade-in inicial e fade-out final leves
            if t < fade_in_s:
                frame = (frame * np.float32(t / fade_in_s)).astype(np.uint8)
            elif t > total_duration - fade_out_s:
                rem = max(0.0, (total_duration - t) / fade_out_s)
                frame = (frame * np.float32(rem)).astype(np.uint8)

            # Selo bíblico discreto no topo
            if badge is not None:
                bfg, binv = badge
                bh, bw = bfg.shape[:2]
                reg = frame[badge_y : badge_y + bh, :bw].astype(np.float32)
                frame[badge_y : badge_y + bh, :bw] = np.clip(reg * binv + bfg, 0, 255).astype(np.uint8)

            # Marca d'água discreta do canal logo abaixo do selo
            if watermark is not None:
                wfg, winv = watermark
                wh, ww = wfg.shape[:2]
                wreg = frame[watermark_y : watermark_y + wh, :ww].astype(np.float32)
                frame[watermark_y : watermark_y + wh, :ww] = np.clip(wreg * winv + wfg, 0, 255).astype(np.uint8)

            # Legenda dinâmica sincronizada palavra por palavra
            if cap_starts:
                c_idx = bisect_right(cap_starts, t) - 1
                if c_idx >= 0:
                    c_start, c_end, fg_premul, inv_alpha = cap_prepared[c_idx]
                    if c_start <= t <= c_end:
                        cap_h, cap_w = fg_premul.shape[:2]
                        y2 = min(frame.shape[0], caption_y + cap_h)
                        h_eff = y2 - caption_y
                        if h_eff > 0:
                            region = frame[caption_y:y2, :cap_w].astype(np.float32)
                            frame[caption_y:y2, :cap_w] = np.clip(
                                region * inv_alpha[:h_eff] + fg_premul[:h_eff], 0, 255
                            ).astype(np.uint8)

            return frame

        voice_audio = concatenate_audioclips(audio_segments)
        music_clip, music_sources, _ = prepare_background_music(
            duration=total_duration,
            work_dir=output_video_path.parent,
            config=config,
        )
        if music_clip is not None:
            full_audio = CompositeAudioClip([voice_audio, music_clip]).with_duration(total_duration)
        else:
            full_audio = voice_audio

        final_video = VideoClip(make_master_frame, duration=total_duration).with_audio(full_audio)
        output_video_path.parent.mkdir(parents=True, exist_ok=True)

        render_logger = _MoviePyRenderLogger(on_render_progress) if on_render_progress else None
        final_video.write_videofile(
            str(output_video_path),
            fps=config.video_fps,
            codec="libx264",
            audio_codec="aac",
            audio_bitrate="192k",
            preset="superfast",
            threads=4,
            ffmpeg_params=["-crf", "24", "-pix_fmt", "yuv420p", "-movflags", "+faststart"],
            logger=render_logger,
        )
        final_video.close()
        full_audio.close()
        if music_clip is not None:
            try:
                music_clip.close()
            except Exception:
                pass
            try:
                voice_audio.close()
            except Exception:
                pass
        return output_video_path
    finally:
        for c in extra_sources:
            try:
                c.close()
            except Exception:
                pass
        for a in audio_segments:
            try:
                a.close()
            except Exception:
                pass
        for m in music_sources:
            try:
                m.close()
            except Exception:
                pass
