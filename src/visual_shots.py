from __future__ import annotations

import re

from src.models import Scene, VisualShot


# Enquadramentos concisos e limpos (sem meta-instruções que causam split-screen
# ou estouram o limite de tokens CLIP do SDXL/FLUX).
SHOT_FRAMINGS: tuple[str, ...] = (
    "Wide establishing shot, full environment and main action clearly visible",
    "Closer medium close-up shot focusing on the character's facial expression and emotional reaction, same clothing and lighting",
    "Dramatic close detail shot focusing on hands, symbolic object, or intense gaze, same clothing and lighting",
    "Alternate cinematic over-the-shoulder angle of the same scene, same clothing and lighting",
)

ENVIRONMENT_SHOT_FRAMINGS: tuple[str, ...] = (
    "Wide establishing shot, full majestic environment and dramatic scale clearly visible",
    "Closer dramatic medium shot highlighting the key atmospheric focal point, same location and lighting",
    "Dramatic low-angle cinematic detail of the environment, same color palette and lighting",
    "Alternate sweeping cinematic perspective of the same location and lighting",
)

MIN_SHOTS_PER_SCENE = 1
MAX_SHOTS_PER_SCENE = 4

_LEADING_FRAMING_RE = re.compile(
    r"^(?:a\s+)?(?:(?:epic|dramatic|cinematic|dynamic|intense|serene|peaceful|majestic|moody|wide|closer|close-up|closeup|medium|medium-wide|full|low-angle|high-angle|over-the-shoulder|action|establishing|panoramic|atmospheric)\s+){1,5}"
    r"(?:shot|view|angle|frame|still|scene|portrait)\s+(?:of|featuring|showing)\s+(?:the\s+)?",
    re.IGNORECASE,
)

_ANCHOR_PLACEHOLDER_RE = re.compile(
    r"\b(?:as\s+described\s+in|from\s+the|from|in\s+the|in|per)\s+character_anchor\b|\bcharacter_anchor\b",
    re.IGNORECASE,
)

_NOISE_SUFFIX_RE = re.compile(
    r",?\s*(?:vertical\s+9:16\s+(?:composition|framing)|no\s+text|no\s+letters|no\s+watermark|no\s+modern\s+objects)",
    re.IGNORECASE,
)

_STOPWORDS_EN = {
    "with", "wearing", "from", "that", "this", "into", "over", "under", "around", "about",
    "young", "older", "elderly", "years", "holding", "carrying", "looking", "very", "dark",
    "light", "long", "short", "warm", "deep", "ancient", "hebrew", "biblical", "modern",
}


def clamp_shots_per_scene(value: int | str | None, default: int = 2) -> int:
    """Valida VISUAL_SHOTS_PER_SCENE sem derrubar o pipeline por typo no .env."""
    try:
        parsed = int(value) if value is not None and str(value).strip() != "" else int(default)
    except (TypeError, ValueError):
        parsed = int(default)
    return max(MIN_SHOTS_PER_SCENE, min(MAX_SHOTS_PER_SCENE, parsed))


def _strip_leading_framing(prompt: str) -> str:
    """Remove prefixos de plano de câmera do roteiro para evitar conflito com o enquadramento do shot."""
    cleaned = " ".join((prompt or "").split()).strip()
    stripped = _LEADING_FRAMING_RE.sub("", cleaned, count=1).strip()
    return stripped or cleaned


def _anchor_tokens(anchor: str) -> list[str]:
    return list(
        dict.fromkeys(
            w for w in re.findall(r"[a-zA-Z]{4,}", (anchor or "").lower()) if w not in _STOPWORDS_EN
        )
    )


def _anchor_already_covered(prompt: str, anchor: str) -> bool:
    a = (anchor or "").strip().lower()
    if not a:
        return True
    p_low = (prompt or "").lower()
    if a in p_low:
        return True
    tokens = _anchor_tokens(a)
    if not tokens:
        return True
    matched = sum(1 for tok in tokens if tok in p_low)
    needed = min(4, max(2, (len(tokens) + 1) // 2))
    return matched >= needed


def _clean_prompt_placeholders(prompt: str, anchor: str) -> str:
    cleaned = " ".join((prompt or "").split()).strip()
    if not cleaned or not _ANCHOR_PLACEHOLDER_RE.search(cleaned):
        return cleaned
    clean_anchor = " ".join((anchor or "").split()).strip().rstrip(".")
    without = _ANCHOR_PLACEHOLDER_RE.sub("", cleaned)
    rep = "" if (not clean_anchor or _anchor_already_covered(without, clean_anchor)) else f"({clean_anchor})"
    out = _ANCHOR_PLACEHOLDER_RE.sub(rep, cleaned)
    out = re.sub(r"\s+,", ",", out)
    out = re.sub(r",\s*,+", ",", out)
    return re.sub(r"\s+", " ", out).strip()


def expand_scene_to_shots(
    scene: Scene,
    shots_per_scene: int = 2,
    character_anchor: str = "",
) -> list[VisualShot]:
    """Deriva os shots de uma cena sem alterar narração nem o script.json antigo."""
    count = clamp_shots_per_scene(shots_per_scene)
    anchor = " ".join((character_anchor or "").split()).strip().rstrip(".")
    has_protagonist = bool(getattr(scene, "has_protagonist", True))

    base_prompt = _clean_prompt_placeholders(scene.image_prompt or "", anchor)
    # Remove redundâncias de câmera/no-watermark para que o prompt fique enxuto e sem contradições.
    body_prompt = _strip_leading_framing(base_prompt)
    body_prompt = _NOISE_SUFFIX_RE.sub("", body_prompt)
    body_prompt = re.sub(r",\s*,+", ",", body_prompt).strip(" ,.")

    framings = SHOT_FRAMINGS if has_protagonist else ENVIRONMENT_SHOT_FRAMINGS
    need_anchor = bool(has_protagonist and anchor and not _anchor_already_covered(body_prompt, anchor))

    shots: list[VisualShot] = []
    for shot_index in range(1, count + 1):
        framing = framings[(shot_index - 1) % len(framings)]
        parts: list[str] = [framing]
        # Coloca a âncora física do personagem LOGO NO INÍCIO (alta atenção no CLIP), nunca enterrada no fim.
        if need_anchor:
            parts.append(anchor)
        if body_prompt:
            parts.append(body_prompt)
        parts.append("vertical 9:16 composition, no text, no watermark")

        shots.append(
            VisualShot(
                scene_index=scene.index,
                shot_index=shot_index,
                image_prompt=", ".join(p.strip(" ,.") for p in parts if p.strip(" ,.")) + ".",
                stock_query=scene.stock_query,
                narration=scene.narration,
                has_protagonist=has_protagonist,
            )
        )
    return shots


def expand_scenes_to_shots(
    scenes: list[Scene],
    shots_per_scene: int = 2,
    character_anchor: str = "",
) -> list[VisualShot]:
    shots: list[VisualShot] = []
    for scene in scenes:
        shots.extend(expand_scene_to_shots(scene, shots_per_scene, character_anchor))
    return shots
