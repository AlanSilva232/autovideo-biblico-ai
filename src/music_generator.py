from __future__ import annotations

import random
import wave
from pathlib import Path

import numpy as np
from moviepy import AudioClip, AudioFileClip, afx, concatenate_audioclips

from src.config import AppConfig


SUPPORTED_AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".ogg", ".flac"}

MUSIC_MOODS: dict[str, str] = {
    "celestial": "Celestial / Orquestral Emotivo (Bíblico)",
    "terror": "Terror / Sombrio Profundo (Drone + Batimento)",
    "tensao": "Suspense / Mistério Investigativo (Pulso Tenso)",
    "calmo": "Calmo / Reflexivo Inspirador (Autoajuda / Estoicismo)",
    "epico": "Épico Cinematográfico (Histórias Gerais)",
}


def _pick_custom_music_file(music_dir: Path, mood: str = "celestial") -> Path | None:
    """Procura música própria em assets/music/<mood>/ e, se não houver, em assets/music/."""
    candidates = [music_dir / mood, music_dir] if mood else [music_dir]
    for folder in candidates:
        if not folder.exists() or not folder.is_dir():
            continue
        files = [
            p for p in folder.iterdir()
            if p.is_file() and p.suffix.lower() in SUPPORTED_AUDIO_EXTS
        ]
        if files:
            return random.choice(files)
    return None


def _write_stereo_wav(output_wav: Path, left: np.ndarray, right: np.ndarray, sample_rate: int = 44100) -> Path:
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


def _add_opening_boom(
    left: np.ndarray,
    right: np.ndarray,
    sample_rate: int,
    start_hz: float = 92.0,
    end_hz: float = 36.0,
    shimmer_freqs: tuple[float, float] = (587.33, 880.0),
) -> None:
    total_samples = len(left)
    boom_start = int(0.04 * sample_rate)
    boom_len = min(total_samples - boom_start, int(1.65 * sample_rate))
    if boom_len <= 0:
        return
    bt = np.arange(boom_len, dtype=np.float32) / float(sample_rate)
    inst_freq = end_hz + (start_hz - end_hz) * np.exp(-bt * 4.5)
    phase = 2.0 * np.pi * np.cumsum(inst_freq) / float(sample_rate)
    boom_env = np.clip(bt / 0.025, 0.0, 1.0) * np.exp(-bt * 2.4)
    sub_boom = (0.72 * np.sin(phase) + 0.22 * np.sin(phase * 2.0) * np.exp(-bt * 5.0)) * boom_env

    f1, f2 = shimmer_freqs
    shimmer_env = np.clip(bt / 0.06, 0.0, 1.0) * np.exp(-bt * 2.8)
    shimmer_l = 0.12 * (np.sin(2.0 * np.pi * f1 * bt) + np.sin(2.0 * np.pi * f2 * bt)) * shimmer_env
    shimmer_r = 0.12 * (np.sin(2.0 * np.pi * (f1 * 1.003) * bt + 0.7) + np.sin(2.0 * np.pi * (f2 * 1.003) * bt)) * shimmer_env
    left[boom_start : boom_start + boom_len] += sub_boom + shimmer_l
    right[boom_start : boom_start + boom_len] += sub_boom + shimmer_r


def _synthesize_terror_track(output_wav: Path, duration: float, sample_rate: int = 44100) -> Path:
    """Trilha sombria/terror: drone grave em Ré frígio, batimento cardíaco lento e sinos metálicos distantes."""
    total_samples = int(round((duration + 0.5) * sample_rate))
    t = np.arange(total_samples, dtype=np.float32) / float(sample_rate)

    # Drone sub-grave inquietante (D1 = 36.71Hz, Eb1 = 38.89Hz batimento lento, A1 = 55Hz)
    lfo_dark = 0.65 + 0.35 * np.sin(2.0 * np.pi * 0.09 * t)
    lfo_eerie = 0.55 + 0.45 * np.sin(2.0 * np.pi * 0.06 * t + 1.4)

    drone_l = (
        0.34 * np.sin(2.0 * np.pi * 36.71 * t)
        + 0.24 * np.sin(2.0 * np.pi * 73.42 * t)
        + 0.16 * np.sin(2.0 * np.pi * 77.78 * t) * lfo_eerie  # 2ª menor sombria (Eb2)
        + 0.14 * np.sin(2.0 * np.pi * 110.00 * t + 0.4)
        + 0.09 * np.sin(2.0 * np.pi * 207.65 * t) * lfo_dark  # trítono tenso (Ab3)
    )
    drone_r = (
        0.34 * np.sin(2.0 * np.pi * 36.85 * t + 0.5)
        + 0.24 * np.sin(2.0 * np.pi * 73.60 * t + 0.3)
        + 0.16 * np.sin(2.0 * np.pi * 77.55 * t + 1.1) * lfo_eerie
        + 0.14 * np.sin(2.0 * np.pi * 110.25 * t)
        + 0.09 * np.sin(2.0 * np.pi * 206.90 * t + 0.9) * lfo_dark
    )

    left = (drone_l * lfo_dark).astype(np.float32)
    right = (drone_r * lfo_dark).astype(np.float32)

    # Batimento cardíaco lento e abafado a cada 1.35s (tensão crescente)
    beat_period = 1.35
    num_beats = int(duration / beat_period)
    for b in range(num_beats):
        for offset_s, amp in ((0.0, 0.30), (0.28, 0.19)):
            start = b * beat_period + offset_s + 1.8
            i0 = int(start * sample_rate)
            i1 = min(total_samples, int((start + 0.32) * sample_rate))
            if i0 >= total_samples:
                break
            lt = t[i0:i1] - start
            freq = 44.0 + 30.0 * np.exp(-lt * 16.0)
            ph = 2.0 * np.pi * np.cumsum(freq) / float(sample_rate)
            pulse = np.sin(ph) * np.clip(lt / 0.015, 0.0, 1.0) * np.exp(-lt * 11.0) * amp
            left[i0:i1] += pulse
            right[i0:i1] += pulse

    # Sinos fantasmagóricos esparsos (notas agudas metálicas com eco longo)
    eerie_notes = [587.33, 622.25, 415.30, 554.37, 466.16]
    bell_step = 4.5
    for idx in range(int(duration / bell_step)):
        start = 2.2 + idx * bell_step
        i0 = int(start * sample_rate)
        i1 = min(total_samples, int((start + 3.8) * sample_rate))
        if i0 >= total_samples:
            break
        lt = t[i0:i1] - start
        nf = eerie_notes[idx % len(eerie_notes)]
        env = np.clip(lt / 0.04, 0.0, 1.0) * np.exp(-lt * 1.15)
        bell = (
            0.55 * np.sin(2.0 * np.pi * nf * lt)
            + 0.30 * np.sin(2.0 * np.pi * (nf * 2.756) * lt) * np.exp(-lt * 2.2)
        ) * env * 0.13
        pan = 0.72 if idx % 2 == 0 else 0.28
        left[i0:i1] += bell * pan
        right[i0:i1] += bell * (1.0 - pan)

    # Reverb cavernoso longo
    for delay_s, decay in ((0.31, 0.34), (0.67, 0.24), (1.05, 0.15)):
        shift = int(delay_s * sample_rate)
        if shift < total_samples:
            left[shift:] += right[:-shift] * decay
            right[shift:] += left[:-shift] * decay

    fade_in_n = min(total_samples, int(1.8 * sample_rate))
    fade_out_n = min(total_samples, int(2.8 * sample_rate))
    if fade_in_n > 0:
        ramp_in = np.linspace(0.0, 1.0, fade_in_n, dtype=np.float32)
        left[:fade_in_n] *= ramp_in
        right[:fade_in_n] *= ramp_in

    _add_opening_boom(left, right, sample_rate, start_hz=76.0, end_hz=30.0, shimmer_freqs=(415.30, 587.33))

    if fade_out_n > 0:
        ramp_out = np.linspace(1.0, 0.0, fade_out_n, dtype=np.float32)
        left[-fade_out_n:] *= ramp_out
        right[-fade_out_n:] *= ramp_out

    return _write_stereo_wav(output_wav, left, right, sample_rate)


def _synthesize_ambient_chord_track(
    output_wav: Path,
    duration: float,
    mood: str = "celestial",
    sample_rate: int = 44100,
) -> Path:
    """
    Sintetiza trilha instrumental original adaptada ao clima do perfil:
    - celestial: Dm9 -> Bbmaj7 -> Fmaj7 -> Csus2 (orquestral quente + harpa)
    - tensao: Am -> Fmaj7 -> Dm9 -> E7sus4 (suspense investigativo com pulso rítmico)
    - calmo: Cmaj9 -> Am9 -> Fmaj7 -> G6 (reflexivo suave para autoajuda/estoicismo)
    - epico: Cm -> Abmaj7 -> Eb -> Bb (cinematográfico heroico)
    """
    if mood == "terror":
        return _synthesize_terror_track(output_wav, duration, sample_rate=sample_rate)

    total_samples = int(round((duration + 0.5) * sample_rate))
    t = np.arange(total_samples, dtype=np.float32) / float(sample_rate)

    if mood == "tensao":
        chords = [
            (55.00, [110.00, 164.81, 220.00, 261.63], [220.00, 261.63, 329.63, 392.00, 329.63]),  # Am7
            (87.31, [174.61, 220.00, 261.63, 329.63], [174.61, 261.63, 329.63, 392.00, 329.63]),  # Fmaj7
            (73.42, [146.83, 174.61, 220.00, 293.66], [220.00, 261.63, 349.23, 329.63, 293.66]),  # Dm
            (82.41, [164.81, 207.65, 246.94, 329.63], [164.81, 246.94, 329.63, 311.13, 246.94]),  # E
        ]
        chord_dur = 3.5
        shimmer = (440.0, 659.25)
    elif mood == "calmo":
        chords = [
            (65.41, [130.81, 196.00, 246.94, 293.66], [261.63, 329.63, 392.00, 493.88, 392.00]),  # Cmaj9
            (55.00, [110.00, 164.81, 220.00, 246.94], [220.00, 261.63, 329.63, 440.00, 329.63]),  # Am9
            (87.31, [174.61, 220.00, 261.63, 329.63], [261.63, 349.23, 440.00, 523.25, 440.00]),  # Fmaj7
            (98.00, [196.00, 246.94, 293.66, 329.63], [246.94, 293.66, 392.00, 493.88, 392.00]),  # G6
        ]
        chord_dur = 4.4
        shimmer = (523.25, 783.99)
    elif mood == "epico":
        chords = [
            (65.41, [130.81, 155.56, 196.00, 261.63], [261.63, 311.13, 392.00, 523.25, 392.00]),  # Cm
            (51.91, [103.83, 155.56, 207.65, 246.94], [207.65, 261.63, 311.13, 392.00, 311.13]),  # Abmaj7
            (77.78, [155.56, 196.00, 233.08, 311.13], [233.08, 311.13, 392.00, 466.16, 392.00]),  # Eb
            (58.27, [116.54, 174.61, 233.08, 293.66], [233.08, 293.66, 349.23, 466.16, 349.23]),  # Bb
        ]
        chord_dur = 3.8
        shimmer = (523.25, 622.25)
    else:  # celestial (padrão bíblico preservado)
        chords = [
            (73.42, [146.83, 220.00, 261.63, 329.63], [293.66, 349.23, 440.00, 523.25, 440.00]),  # Dm9
            (58.27, [116.54, 174.61, 220.00, 293.66], [233.08, 293.66, 349.23, 440.00, 349.23]),  # Bbmaj7
            (87.31, [174.61, 220.00, 261.63, 329.63], [261.63, 349.23, 440.00, 523.25, 440.00]),  # Fmaj7
            (65.41, [130.81, 196.00, 261.63, 293.66], [261.63, 293.66, 392.00, 523.25, 392.00]),  # Csus2
        ]
        chord_dur = 4.0
        shimmer = (587.33, 880.0)

    left = np.zeros(total_samples, dtype=np.float32)
    right = np.zeros(total_samples, dtype=np.float32)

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
        atk = np.clip(local_t / 0.85, 0.0, 1.0)
        rel = np.clip((chord_dur + 0.75 - local_t) / 0.95, 0.0, 1.0)
        env = (atk * rel).astype(np.float32)

        bass = 0.24 * np.sin(2.0 * np.pi * bass_hz * local_t) + 0.08 * np.sin(2.0 * np.pi * bass_hz * 2.0 * local_t)

        pad_l = np.zeros_like(local_t)
        pad_r = np.zeros_like(local_t)
        for v_idx, f in enumerate(pad_freqs):
            detune = 1.0 + (0.0022 if v_idx % 2 == 0 else -0.0022)
            wave_l = np.sin(2.0 * np.pi * f * local_t) + 0.18 * np.sin(2.0 * np.pi * (f * 2.0) * local_t + 0.4)
            wave_r = np.sin(2.0 * np.pi * (f * detune) * local_t + 0.7) + 0.18 * np.sin(2.0 * np.pi * (f * 2.0 * detune) * local_t)
            pad_l += wave_l
            pad_r += wave_r

        pad_l = (pad_l / len(pad_freqs)) * 0.42
        pad_r = (pad_r / len(pad_freqs)) * 0.42

        left[i0:i1] += (bass + pad_l) * env * breath_l[i0:i1]
        right[i0:i1] += (bass + pad_r) * env * breath_r[i0:i1]

        note_step = chord_dur / len(arp_freqs)
        for n_idx, nf in enumerate(arp_freqs):
            n_start = start_s + n_idx * note_step
            ni0 = int(n_start * sample_rate)
            ni1 = min(total_samples, int((n_start + 2.4) * sample_rate))
            if ni0 >= total_samples:
                break
            nt = t[ni0:ni1] - n_start
            n_env = np.clip(nt / 0.025, 0.0, 1.0) * np.exp(-nt * (2.6 if mood == "tensao" else 1.9))
            pluck = (
                0.75 * np.sin(2.0 * np.pi * nf * nt)
                + 0.20 * np.sin(2.0 * np.pi * nf * 2.0 * nt) * np.exp(-nt * 3.5)
                + 0.06 * np.sin(2.0 * np.pi * nf * 3.0 * nt) * np.exp(-nt * 5.0)
            ) * n_env * (0.16 if mood == "calmo" else 0.19)
            pan_l = 0.65 if n_idx % 2 == 0 else 0.35
            pan_r = 1.0 - pan_l
            left[ni0:ni1] += pluck * pan_l
            right[ni0:ni1] += pluck * pan_r

    # Pulso suave de suspense no modo "tensao"
    if mood == "tensao":
        tick_step = 0.5
        for idx in range(int(duration / tick_step)):
            start = 1.6 + idx * tick_step
            i0 = int(start * sample_rate)
            i1 = min(total_samples, int((start + 0.12) * sample_rate))
            if i0 >= total_samples:
                break
            lt = t[i0:i1] - start
            freq = 68.0 if idx % 2 == 0 else 56.0
            pulse = np.sin(2.0 * np.pi * freq * lt) * np.exp(-lt * 22.0) * 0.14
            left[i0:i1] += pulse
            right[i0:i1] += pulse

    for delay_s, decay in ((0.24, 0.28), (0.49, 0.18), (0.81, 0.11)):
        shift = int(delay_s * sample_rate)
        if shift < total_samples:
            left[shift:] += right[:-shift] * decay
            right[shift:] += left[:-shift] * decay

    fade_in_n = min(total_samples, int(1.6 * sample_rate))
    fade_out_n = min(total_samples, int(2.8 * sample_rate))
    if fade_in_n > 0:
        ramp_in = np.linspace(0.0, 1.0, fade_in_n, dtype=np.float32)
        left[:fade_in_n] *= ramp_in
        right[:fade_in_n] *= ramp_in

    if mood != "calmo":
        _add_opening_boom(left, right, sample_rate, shimmer_freqs=shimmer)

    if fade_out_n > 0:
        ramp_out = np.linspace(1.0, 0.0, fade_out_n, dtype=np.float32)
        left[-fade_out_n:] *= ramp_out
        right[-fade_out_n:] *= ramp_out

    return _write_stereo_wav(output_wav, left, right, sample_rate)


def _synthesize_ambient_biblical_track(output_wav: Path, duration: float, sample_rate: int = 44100) -> Path:
    """Compatibilidade retroativa com chamadas antigas."""
    return _synthesize_ambient_chord_track(output_wav, duration=duration, mood="celestial", sample_rate=sample_rate)


def prepare_background_music(
    duration: float,
    work_dir: Path,
    config: AppConfig,
) -> tuple[AudioClip | None, list[AudioFileClip], str]:
    """
    Retorna o clipe de trilha sonora pronta para mixar com a narração:
    - Usa música própria de assets/music/<mood>/ ou assets/music/ se existir;
    - Caso contrário, gera trilha instrumental original adaptada ao clima do perfil (100% livre de direitos autorais).
    """
    if not config.music_enabled:
        return None, [], "desativada"

    mood = (getattr(config, "music_mood", "celestial") or "celestial").strip().lower()
    if mood not in MUSIC_MOODS:
        mood = "celestial"

    custom_file = _pick_custom_music_file(config.music_dir, mood=mood)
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

    synth_path = work_dir / "audio" / f"trilha_{mood}.wav"
    _synthesize_ambient_chord_track(synth_path, duration=duration, mood=mood)
    src = AudioFileClip(str(synth_path))
    opened.append(src)
    clip = src.subclipped(0, min(duration, float(src.duration or duration))).with_effects([
        afx.MultiplyVolume(config.music_volume),
    ])
    return clip, opened, f"trilha {mood} instrumental (gerada)"
