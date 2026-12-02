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
class SceneAsset:
    scene_index: int
    media_path: Path
    media_type: Literal["image", "video"]
    provider: str


@dataclass
class CaptionChunk:
    words: list[WordTiming]
    start: float
    end: float
