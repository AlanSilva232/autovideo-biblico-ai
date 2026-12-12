from __future__ import annotations

from src.models import Scene, VisualShot


# Enquadramentos determinísticos. O primeiro estabelece o lugar/ação; o
# segundo aproxima para reação/detalhe. Os demais só são usados se o usuário
# aumentar VISUAL_SHOTS_PER_SCENE.
SHOT_FRAMINGS: tuple[str, ...] = (
    (
        "Wide establishing shot, full environment and main action clearly visible, "
        "vertical 9:16 composition, cinematic depth, no text, no letters, no watermark"
    ),
    (
        "Closer medium close-up shot of the protagonist's reaction and the key emotional detail "
        "of the same moment, same character, same clothing, same location and lighting, "
        "vertical 9:16 composition, cinematic depth, no text, no letters, no watermark"
    ),
    (
        "Dramatic detail shot focusing on hands, symbolic object or facial expression within "
        "the same moment, same character, same clothing, same location and lighting, "
        "vertical 9:16 composition, no text, no letters, no watermark"
    ),
    (
        "Alternate over-the-shoulder angle of the same moment, same character, same clothing, "
        "same location and lighting, vertical 9:16 composition, cinematic depth, "
        "no text, no letters, no watermark"
    ),
)

MIN_SHOTS_PER_SCENE = 1
MAX_SHOTS_PER_SCENE = 4


def clamp_shots_per_scene(value: int | str | None, default: int = 2) -> int:
    """Valida VISUAL_SHOTS_PER_SCENE sem derrubar o pipeline por typo no .env."""
    try:
        parsed = int(value) if value is not None and str(value).strip() != "" else int(default)
    except (TypeError, ValueError):
        parsed = int(default)
    return max(MIN_SHOTS_PER_SCENE, min(MAX_SHOTS_PER_SCENE, parsed))


def expand_scene_to_shots(
    scene: Scene,
    shots_per_scene: int = 2,
    character_anchor: str = "",
) -> list[VisualShot]:
    """Deriva os shots de uma cena sem alterar narração nem o script.json antigo."""
    count = clamp_shots_per_scene(shots_per_scene)
    base_prompt = " ".join((scene.image_prompt or "").split()).strip()
    anchor = " ".join((character_anchor or "").split()).strip()

    shots: list[VisualShot] = []
    for shot_index in range(1, count + 1):
        framing = SHOT_FRAMINGS[(shot_index - 1) % len(SHOT_FRAMINGS)]
        parts = [framing]
        if base_prompt:
            parts.append(base_prompt)
        # Só repete a âncora se ela ainda não estiver embutida no prompt da cena.
        if anchor and anchor.lower() not in base_prompt.lower():
            parts.append(f"Consistent protagonist appearance: {anchor}")
        if count > 1:
            parts.append(
                "Continuity: this is the same biblical moment as the other shot of this scene; "
                "keep identity, wardrobe, setting, color palette and lighting consistent."
            )
        shots.append(
            VisualShot(
                scene_index=scene.index,
                shot_index=shot_index,
                image_prompt=". ".join(p.rstrip(".") for p in parts if p) + ".",
                stock_query=scene.stock_query,
                narration=scene.narration,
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
