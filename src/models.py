from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal


@dataclass
class Scene:
    index: int
    narration: str
    image_prompt: str
    stock_query: str
    has_protagonist: bool = True


@dataclass
class VideoScript:
    topic: str
    title: str
    description: str
    hashtags: list[str]
    visual_style: str
    bible_reference: str = ""
    character_anchor: str = ""
    narrative_angle: str = ""
    scenes: list[Scene] = field(default_factory=list)


@dataclass
class WordTiming:
    word: str
    start: float  # segundos relativos ao início da cena ou do vídeo
    end: float


@dataclass
class SceneAudio:
    scene_index: int
    audio_path: Path
    duration: float
    words: list[WordTiming] = field(default_factory=list)


@dataclass
class VisualShot:
    """Um enquadramento visual dentro de uma cena de narração.

    Uma cena continua tendo um único áudio/legenda, mas pode ter vários
    shots (por padrão 2), totalizando 12 imagens em um roteiro de 6 cenas.
    """

    scene_index: int
    shot_index: int
    image_prompt: str
    stock_query: str = ""
    narration: str = ""
    has_protagonist: bool = True

    @property
    def filename(self) -> str:
        return f"scene_{self.scene_index:02d}_shot_{self.shot_index:02d}.jpg"


@dataclass
class SceneAsset:
    scene_index: int
    media_path: Path
    media_type: Literal["image", "video"]
    provider: str
    shot_index: int = 1
    image_prompt: str = ""


@dataclass
class CaptionChunk:
    words: list[WordTiming]
    start: float
    end: float
