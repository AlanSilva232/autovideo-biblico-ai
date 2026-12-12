from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from src.models import SceneAsset, SceneAudio


@dataclass(frozen=True)
class VisualSlot:
    """Intervalo de um shot na timeline final (segundos)."""

    scene_index: int
    shot_index: int
    asset: SceneAsset
    start: float
    end: float

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)


def build_visual_slots(
    scene_assets: list[SceneAsset],
    scene_audios: list[SceneAudio],
    scene_pause_seconds: float = 0.32,
    end_hold_seconds: float = 1.6,
) -> tuple[list[VisualSlot], list[SceneAudio], float]:
    """Agrupa assets por cena e divide cada cena entre seus shots.

    A timeline de voz/legendas não muda: cada cena continua ocupando
    ``audio.duration + pause`` (ou ``+ end_hold`` na última). Dentro desse
    intervalo, os shots dividem o tempo em partes iguais.

    Retorna (slots_visuais, audios_ajustados_para_legenda, duracao_total).
    """
    if not scene_audios:
        raise ValueError("Nenhum áudio de cena informado para montar os slots visuais.")

    assets_by_scene: dict[int, list[SceneAsset]] = defaultdict(list)
    for asset in scene_assets:
        assets_by_scene[asset.scene_index].append(asset)
    for assets in assets_by_scene.values():
        assets.sort(key=lambda a: (a.shot_index, str(a.media_path)))

    audio_scene_indexes = [a.scene_index for a in scene_audios]
    missing = [idx for idx in audio_scene_indexes if not assets_by_scene.get(idx)]
    if missing:
        raise ValueError(f"Cenas sem visual correspondente: {missing}")
    extra = sorted(set(assets_by_scene) - set(audio_scene_indexes))
    if extra:
        raise ValueError(f"Visuais sem áudio de cena correspondente: {extra}")

    pause_s = max(0.0, float(scene_pause_seconds))
    slots: list[VisualSlot] = []
    adjusted_audios: list[SceneAudio] = []
    cursor = 0.0

    for pos, audio in enumerate(scene_audios):
        is_last = pos == len(scene_audios) - 1
        scene_duration = float(audio.duration) + (float(end_hold_seconds) if is_last else pause_s)
        scene_start = cursor
        scene_end = cursor + scene_duration

        assets = assets_by_scene[audio.scene_index]
        shot_duration = scene_duration / len(assets)
        for shot_pos, asset in enumerate(assets):
            start = scene_start + shot_pos * shot_duration
            end = scene_end if shot_pos == len(assets) - 1 else start + shot_duration
            slots.append(
                VisualSlot(
                    scene_index=audio.scene_index,
                    shot_index=asset.shot_index,
                    asset=asset,
                    start=start,
                    end=end,
                )
            )

        adjusted_audios.append(
            SceneAudio(
                scene_index=audio.scene_index,
                audio_path=audio.audio_path,
                duration=scene_duration,
                words=audio.words,
            )
        )
        cursor = scene_end

    return slots, adjusted_audios, cursor
