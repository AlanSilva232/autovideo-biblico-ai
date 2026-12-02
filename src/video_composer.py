from __future__ import annotations

from bisect import bisect_right
from pathlib import Path

import numpy as np
from moviepy import (
    AudioClip,
    AudioFileClip,
    CompositeAudioClip,
    CompositeVideoClip,
    VideoClip,
    VideoFileClip,
    concatenate_audioclips,
    concatenate_videoclips,
    vfx,
)
from PIL import Image, ImageDraw, ImageEnhance, ImageOps

from src.caption_generator import CaptionOverlay, _load_font, build_dynamic_caption_overlays
from src.config import AppConfig
from src.models import SceneAsset, SceneAudio
from src.music_generator import prepare_background_music


def _make_reference_badge(bible_reference: str, video_width: int) -> tuple[np.ndarray, np.ndarray] | None:
    """Cria um selo dourado discreto no topo com a referência bíblica (ex: DANIEL 6:16-23)."""
    ref = bible_reference.strip().upper()
    if not ref:
        return None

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
        outline=(255, 212, 71, 220),
        width=3,
    )
    tx = (video_width - tw) // 2
    ty = (badge_h - th) // 2 - bbox[1]
    draw.text((tx, ty), ref, font=font, fill=(255, 220, 102, 255), stroke_width=2, stroke_fill=(0, 0, 0, 210))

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
    grad_img = Image.fromarray(overlay, mode="RGBA")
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


def _make_cinematic_motion_clip(
    image_path: Path,
    duration: float,
    width: int,
    height: int,
    scene_index: int,
) -> VideoClip:
    """
    Aplica movimentos de câmera cinematográficos variados por cena (zoom-in, pan lateral,
    zoom-out, tilt vertical) para que cada cena da história tenha ritmo e dinamismo reais.
    """
    overscan = 1.24
    overscan_w = int(round(width * overscan))
    overscan_h = int(round(height * overscan))
    base_img = _add_cinematic_vignette(_fit_image_cover(image_path, overscan_w, overscan_h))

    motion_mode = (scene_index - 1) % 5

    def make_frame(t: float) -> np.ndarray:
        p = min(1.0, max(0.0, t / max(duration, 0.001)))
        # Curva suave ease-in-out
        eased = 0.5 - 0.5 * np.cos(np.pi * p)

        if motion_mode == 0:
            # Zoom-in dramático no centro
            scale = 1.00 + 0.20 * eased
            pan_x, pan_y = 0.5, 0.48
        elif motion_mode == 1:
            # Pan cinematográfico esquerda -> direita com leve aproximação
            scale = 1.15 + 0.05 * eased
            pan_x = 0.15 + 0.70 * eased
            pan_y = 0.48
        elif motion_mode == 2:
            # Zoom-out revelando o cenário
            scale = 1.21 - 0.19 * eased
            pan_x, pan_y = 0.5, 0.50
        elif motion_mode == 3:
            # Pan direita -> esquerda com leve subida vertical
            scale = 1.16 + 0.05 * eased
            pan_x = 0.85 - 0.70 * eased
            pan_y = 0.62 - 0.22 * eased
        else:
            # Tilt vertical suave de baixo para cima + aproximação
            scale = 1.08 + 0.14 * eased
            pan_x = 0.5
            pan_y = 0.72 - 0.42 * eased

        crop_w = min(overscan_w, int(round(overscan_w / scale)))
        crop_h = min(overscan_h, int(round(overscan_h / scale)))
        max_left = max(0, overscan_w - crop_w)
        max_top = max(0, overscan_h - crop_h)
        left = int(round(max_left * pan_x))
        top = int(round(max_top * pan_y))

        cropped = base_img.crop((left, top, left + crop_w, top + crop_h))
        resized = cropped.resize((width, height), resample=Image.Resampling.BILINEAR)
        return np.array(resized)

    return VideoClip(make_frame, duration=duration)


def _make_video_scene_clip(
    video_path: Path,
    duration: float,
    width: int,
    height: int,
) -> tuple[VideoClip, list[VideoFileClip]]:
    """Ajusta um vídeo stock (Pexels) para 9:16 (center-crop) e exatamente a duração da cena."""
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

    def apply_vignette(frame: np.ndarray) -> np.ndarray:
        out = frame.copy()
        bottom = out[height - grad_h :].astype(np.float32)
        out[height - grad_h :] = (bottom * (1.0 - alpha_col)).astype(np.uint8)
        return out

    clip = clip.image_transform(apply_vignette)
    return clip, opened_sources


def _make_silence(duration: float, fps: int = 44100) -> AudioClip:
    return AudioClip(lambda t: np.zeros((len(t), 2)) if np.ndim(t) else np.zeros(2), duration=duration, fps=fps)


def _attach_fast_captions(
    base_video: VideoClip,
    overlays: list[CaptionOverlay],
    caption_y: int,
    bible_reference: str = "",
) -> VideoClip:
    """Aplica legendas RGBA e selo bíblico discreto diretamente nas faixas de pixels em O(log N)."""
    badge = _make_reference_badge(bible_reference, base_video.size[0]) if bible_reference else None
    badge_y = 58

    if not overlays and badge is None:
        return base_video

    sorted_overlays = sorted(overlays, key=lambda o: o.start)
    starts = [o.start for o in sorted_overlays]

    prepared: list[tuple[float, float, np.ndarray, np.ndarray]] = []
    for ov in sorted_overlays:
        rgba = ov.image_rgba
        alpha = rgba[:, :, 3:4].astype(np.float32) / 255.0
        fg_premul = rgba[:, :, :3].astype(np.float32) * alpha
        inv_alpha = 1.0 - alpha
        prepared.append((ov.start, ov.end, fg_premul, inv_alpha))

    def blend_caption(get_frame, t: float) -> np.ndarray:
        frame = get_frame(t)
        out: np.ndarray | None = None

        if badge is not None:
            bfg, binv = badge
            bh, bw = bfg.shape[:2]
            out = frame.copy()
            reg = out[badge_y : badge_y + bh, :bw].astype(np.float32)
            out[badge_y : badge_y + bh, :bw] = np.clip(reg * binv + bfg, 0, 255).astype(np.uint8)

        idx = bisect_right(starts, t) - 1
        if idx >= 0:
            start, end, fg_premul, inv_alpha = prepared[idx]
            if start <= t <= end:
                if out is None:
                    out = frame.copy()
                cap_h, cap_w = fg_premul.shape[:2]
                y2 = min(out.shape[0], caption_y + cap_h)
                h_eff = y2 - caption_y
                if h_eff > 0:
                    region = out[caption_y:y2, :cap_w].astype(np.float32)
                    blended = region * inv_alpha[:h_eff] + fg_premul[:h_eff]
                    out[caption_y:y2, :cap_w] = np.clip(blended, 0, 255).astype(np.uint8)

        return out if out is not None else frame

    return base_video.transform(blend_caption)


def compose_video(
    scene_assets: list[SceneAsset],
    scene_audios: list[SceneAudio],
    output_video_path: Path,
    srt_output_path: Path,
    config: AppConfig,
    bible_reference: str = "",
) -> Path:
    """Monta o vídeo vertical 9:16 com cenas animadas, transições suaves, narração e legendas dinâmicas."""
    if len(scene_assets) != len(scene_audios):
        raise ValueError("Quantidade de visuais e áudios de cena não coincide.")

    scene_video_clips: list[VideoClip] = []
    audio_segments: list[AudioClip] = []
    extra_sources: list[VideoFileClip] = []
    music_sources: list[AudioFileClip] = []
    adjusted_audios: list[SceneAudio] = []

    crossfade_s = 0.35
    pause_s = max(0.0, config.scene_pause_seconds)

    try:
        timeline_cursor = 0.0
        positioned_clips: list[VideoClip] = []

        for idx, (asset, sa) in enumerate(zip(scene_assets, scene_audios)):
            is_last = idx == len(scene_assets) - 1
            # Na cena final (Mensagem Final), segura 1.6s a mais com a trilha encerrando suavemente
            end_hold = 1.6 if (is_last and config.music_enabled) else 0.55
            scene_slot_dur = sa.duration + (end_hold if is_last else pause_s)

            clip_dur = scene_slot_dur + (crossfade_s if not is_last else 0.0)

            audio_clip = AudioFileClip(str(sa.audio_path))
            audio_segments.append(audio_clip)
            if is_last:
                audio_segments.append(_make_silence(end_hold))
            elif pause_s > 0:
                audio_segments.append(_make_silence(pause_s))

            adjusted_audios.append(
                SceneAudio(
                    scene_index=sa.scene_index,
                    audio_path=sa.audio_path,
                    duration=scene_slot_dur,
                    words=sa.words,
                )
            )

            if asset.media_type == "video":
                vclip, srcs = _make_video_scene_clip(
                    asset.media_path,
                    clip_dur,
                    config.video_width,
                    config.video_height,
                )
                extra_sources.extend(srcs)
            else:
                vclip = _make_cinematic_motion_clip(
                    asset.media_path,
                    clip_dur,
                    config.video_width,
                    config.video_height,
                    asset.scene_index,
                )

            if idx > 0:
                vclip = vclip.with_effects([vfx.CrossFadeIn(crossfade_s)])
            if idx == 0:
                vclip = vclip.with_effects([vfx.FadeIn(0.35)])
            if is_last:
                vclip = vclip.with_effects([vfx.FadeOut(0.95)])

            positioned_clips.append(vclip.with_start(timeline_cursor))
            scene_video_clips.append(vclip)
            timeline_cursor += scene_slot_dur

        base_video = CompositeVideoClip(
            positioned_clips,
            size=(config.video_width, config.video_height),
        ).with_duration(timeline_cursor)
        voice_audio = concatenate_audioclips(audio_segments)

        # Mixa trilha sonora instrumental suave atrás da narração
        music_clip, music_sources, _ = prepare_background_music(
            duration=timeline_cursor,
            work_dir=output_video_path.parent,
            config=config,
        )
        if music_clip is not None:
            full_audio = CompositeAudioClip([voice_audio, music_clip]).with_duration(timeline_cursor)
        else:
            full_audio = voice_audio

        overlays, _ = build_dynamic_caption_overlays(
            adjusted_audios,
            config=config,
            srt_output_path=srt_output_path,
        )

        caption_y = int(config.video_height * 0.66)
        captioned_video = _attach_fast_captions(
            base_video,
            overlays,
            caption_y,
            bible_reference=bible_reference,
        )
        final_video = captioned_video.with_audio(full_audio)

        output_video_path.parent.mkdir(parents=True, exist_ok=True)
        final_video.write_videofile(
            str(output_video_path),
            fps=config.video_fps,
            codec="libx264",
            audio_codec="aac",
            audio_bitrate="192k",
            preset="veryfast",
            threads=4,
            ffmpeg_params=["-pix_fmt", "yuv420p", "-movflags", "+faststart"],
            logger=None,
        )
        final_video.close()
        captioned_video.close()
        base_video.close()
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
        for c in scene_video_clips:
            try:
                c.close()
            except Exception:
                pass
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
