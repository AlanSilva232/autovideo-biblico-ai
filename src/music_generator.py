from __future__ import annotations

import random
import wave
from pathlib import Path

import numpy as np
from moviepy import AudioClip, AudioFileClip, afx, concatenate_audioclips

from src.config import AppConfig


SUPPORTED_AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".ogg", ".flac"}


def _pick_custom_music_file(music_dir: Path) -> Path | None:
    if not music_dir.exists() or not music_dir.is_dir():
        return None
    files = [
        p for p in music_dir.iterdir()
        if p.is_file() and p.suffix.lower() in SUPPORTED_AUDIO_EXTS
    ]
    if not files:
        return None
    return random.choice(files)


def _synthesize_ambient_biblical_track(output_wav: Path, duration: float, sample_rate: int = 44100) -> Path:
    """
    Sintetiza uma trilha sonora instrumental cinematográfica quente, suave e 100% livre de direitos autorais:
    - Progressão emotiva clássica de cinema épico: Dm9 -> Bbmaj7 -> Fmaj7 -> Csus2
    - Camada de pad orquestral quente em estéreo + notas suaves de harpa/piano com eco/reverb
    """
    total_samples = int(round((duration + 0.5) * sample_rate))
    t = np.arange(total_samples, dtype=np.float32) / float(sample_rate)

    # Frequências (Hz) — progressão emotiva em Ré menor (Dm -> Bb -> F -> C)
    # Cada acorde dura 4.0 segundos (ciclo completo de 16.0s)
    chords = [
        # (baixo, [vozes do pad], [arpejo suave de harpa/piano])
        (73.42, [146.83, 220.00, 261.63, 329.63], [293.66, 349.23, 440.00, 523.25, 440.00]),  # Dm9
        (58.27, [116.54, 174.61, 220.00, 293.66], [233.08, 293.66, 349.23, 440.00, 349.23]),  # Bbmaj7
        (87.31, [174.61, 220.00, 261.63, 329.63], [261.63, 349.23, 440.00, 523.25, 440.00]),  # Fmaj7
        (65.41, [130.81, 196.00, 261.63, 293.66], [261.63, 293.66, 392.00, 523.25, 392.00]),  # Csus2
    ]

    chord_dur = 4.0
    left = np.zeros(total_samples, dtype=np.float32)
    right = np.zeros(total_samples, dtype=np.float32)

    # Modulação lenta para respiração orgânica do pad orquestral
    breath_l = 0.85 + 0.15 * np.sin(2.0 * np.pi * 0.16 * t)
    breath_r = 0.85 + 0.15 * np.sin(2.0 * np.pi * 0.16 * t + 1.1)

    num_chords_total = int(np.ceil(duration / chord_dur)) + 1
    for c_idx in range(num_chords_total):
        bass_hz, pad_freqs, arp_freqs = chords[c_idx % len(chords)]
        start_s = c_idx * chord_dur
        i0 = int(start_s * sample_rate)
        i1 = min(total_samples, int((start_s + chord_dur + 0.8) * sample_rate))
        if i0 >= total_samples:
            break

        local_t = t[i0:i1] - start_s
        # Envelope suave com crossfade entre acordes
        atk = np.clip(local_t / 0.85, 0.0, 1.0)
        rel = np.clip((chord_dur + 0.75 - local_t) / 0.95, 0.0, 1.0)
        env = (atk * rel).astype(np.float32)

        # Baixo quente (cello profundo)
        bass = 0.24 * np.sin(2.0 * np.pi * bass_hz * local_t) + 0.08 * np.sin(2.0 * np.pi * bass_hz * 2.0 * local_t)

        pad_l = np.zeros_like(local_t)
        pad_r = np.zeros_like(local_t)
        for v_idx, f in enumerate(pad_freqs):
            detune = 1.0 + (0.0022 if v_idx % 2 == 0 else -0.0022)
            # Timbre quente (fundamental + 2º harmônico suave, sem agudos estridentes)
            wave_l = np.sin(2.0 * np.pi * f * local_t) + 0.18 * np.sin(2.0 * np.pi * (f * 2.0) * local_t + 0.4)
            wave_r = np.sin(2.0 * np.pi * (f * detune) * local_t + 0.7) + 0.18 * np.sin(2.0 * np.pi * (f * 2.0 * detune) * local_t)
            pad_l += wave_l
            pad_r += wave_r

        pad_l = (pad_l / len(pad_freqs)) * 0.42
        pad_r = (pad_r / len(pad_freqs)) * 0.42

        left[i0:i1] += (bass + pad_l) * env * breath_l[i0:i1]
        right[i0:i1] += (bass + pad_r) * env * breath_r[i0:i1]

        # Arpejo delicado estilo harpa/piano suave
        note_step = chord_dur / len(arp_freqs)
        for n_idx, nf in enumerate(arp_freqs):
            n_start = start_s + n_idx * note_step
            ni0 = int(n_start * sample_rate)
            ni1 = min(total_samples, int((n_start + 2.4) * sample_rate))
            if ni0 >= total_samples:
                break
            nt = t[ni0:ni1] - n_start
            n_env = np.clip(nt / 0.025, 0.0, 1.0) * np.exp(-nt * 1.9)
            pluck = (
                0.75 * np.sin(2.0 * np.pi * nf * nt)
                + 0.20 * np.sin(2.0 * np.pi * nf * 2.0 * nt) * np.exp(-nt * 3.5)
                + 0.06 * np.sin(2.0 * np.pi * nf * 3.0 * nt) * np.exp(-nt * 5.0)
            ) * n_env * 0.19
            pan_l = 0.65 if n_idx % 2 == 0 else 0.35
            pan_r = 1.0 - pan_l
            left[ni0:ni1] += pluck * pan_l
            right[ni0:ni1] += pluck * pan_r

    # Reverb / ambiência de catedral suave (multi-tap stereo delay)
    for delay_s, decay in ((0.24, 0.28), (0.49, 0.18), (0.81, 0.11)):
        shift = int(delay_s * sample_rate)
        if shift < total_samples:
            left[shift:] += right[:-shift] * decay
            right[shift:] += left[:-shift] * decay

    # Fade-in mais rápido do pad para dar espaço ao impacto cinematográfico inicial (0–1.5s)
    fade_in_n = min(total_samples, int(1.6 * sample_rate))
    fade_out_n = min(total_samples, int(2.8 * sample_rate))
    if fade_in_n > 0:
        ramp_in = np.linspace(0.0, 1.0, fade_in_n, dtype=np.float32)
        left[:fade_in_n] *= ramp_in
        right[:fade_in_n] *= ramp_in

    # Impacto cinematográfico nos primeiros 0.04s–1.65s (sub-bass boom + brilho sutil estilo trailer)
    boom_start = int(0.04 * sample_rate)
    boom_len = min(total_samples - boom_start, int(1.65 * sample_rate))
    if boom_len > 0:
        bt = np.arange(boom_len, dtype=np.float32) / float(sample_rate)
        # Varredura grave 92Hz -> 36Hz (sensação de tambor épico/cinema sem agredir a fala)
        inst_freq = 36.0 + 56.0 * np.exp(-bt * 4.5)
        phase = 2.0 * np.pi * np.cumsum(inst_freq) / float(sample_rate)
        boom_env = np.clip(bt / 0.025, 0.0, 1.0) * np.exp(-bt * 2.4)
        sub_boom = (0.72 * np.sin(phase) + 0.22 * np.sin(phase * 2.0) * np.exp(-bt * 5.0)) * boom_env
        # Brilho harmônico suave (acorde Ré menor etéreo) acompanhando o impacto
        shimmer_env = np.clip(bt / 0.06, 0.0, 1.0) * np.exp(-bt * 2.8)
        shimmer_l = 0.12 * (np.sin(2.0 * np.pi * 587.33 * bt) + np.sin(2.0 * np.pi * 880.0 * bt)) * shimmer_env
        shimmer_r = 0.12 * (np.sin(2.0 * np.pi * 588.5 * bt + 0.7) + np.sin(2.0 * np.pi * 881.8 * bt)) * shimmer_env
        left[boom_start : boom_start + boom_len] += sub_boom + shimmer_l
        right[boom_start : boom_start + boom_len] += sub_boom + shimmer_r

    if fade_out_n > 0:
        ramp_out = np.linspace(1.0, 0.0, fade_out_n, dtype=np.float32)
        left[-fade_out_n:] *= ramp_out
        right[-fade_out_n:] *= ramp_out

    # Normalização suave (headroom confortável para mixagem atrás da narração)
    peak = max(float(np.max(np.abs(left))), float(np.max(np.abs(right))), 1e-6)
    scale = 0.78 / peak
    stereo = np.stack([left * scale, right * scale], axis=1)
    pcm16 = np.clip(stereo * 32767.0, -32768, 32767).astype("<i2")

    output_wav.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(output_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16.tobytes())

    return output_wav


def prepare_background_music(
    duration: float,
    work_dir: Path,
    config: AppConfig,
) -> tuple[AudioClip | None, list[AudioFileClip], str]:
    """
    Retorna o clipe de trilha sonora pronta para mixar com a narração:
    - Usa música própria de assets/music/ se existir;
    - Caso contrário, gera trilha instrumental cinematográfica original (100% livre de direitos autorais).
    """
    if not config.music_enabled:
        return None, [], "desativada"

    custom_file = _pick_custom_music_file(config.music_dir)
    opened: list[AudioFileClip] = []

    if custom_file is not None:
        src = AudioFileClip(str(custom_file))
        opened.append(src)
        src_dur = float(src.duration or 0.0)
        if src_dur <= 0:
            src.close()
            opened.clear()
            custom_file = None
        else:
            if src_dur >= duration:
                clip = src.subclipped(0, duration)
            else:
                repeats = int(duration // src_dur) + 1
                clip = concatenate_audioclips([src] * repeats).subclipped(0, duration)
            clip = clip.with_effects([
                afx.AudioFadeIn(1.5),
                afx.AudioFadeOut(2.5),
                afx.MultiplyVolume(config.music_volume),
            ])
            return clip, opened, f"arquivo próprio ({custom_file.name})"

    synth_path = work_dir / "audio" / "trilha_cinematografica.wav"
    _synthesize_ambient_biblical_track(synth_path, duration=duration)
    src = AudioFileClip(str(synth_path))
    opened.append(src)
    clip = src.subclipped(0, min(duration, float(src.duration or duration))).with_effects([
        afx.MultiplyVolume(config.music_volume),
    ])
    return clip, opened, "trilha bíblica instrumental (gerada)"
