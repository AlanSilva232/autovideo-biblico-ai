from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class VisualStylePreset:
    key: str
    label: str
    llm_guidance: str
    prompt_suffix: str


VISUAL_STYLES: dict[str, VisualStylePreset] = {
    "ilustracao": VisualStylePreset(
        key="ilustracao",
        label="Ilustração Bíblica Dourada (estilo Gemini)",
        llm_guidance=(
            "Estilo visual escolhido: ILUSTRAÇÃO BÍBLICA PINTADA CINEMATOGRÁFICA (semi-realista com pinceladas ricas, "
            "raios dourados celestiais, paleta quente de deserto e ouro, composição heroica e inspiradora). "
            "Priorize planos abertos e médios dramáticos (wide shot, medium shot, over-the-shoulder shot) "
            "com personagens em trajes antigos autênticos. Na última cena (Mensagem Final), crie um amanhecer sereno "
            "com nuvens douradas e raios de sol majestosos."
        ),
        prompt_suffix=(
            "stunning semi-realistic biblical digital illustration, painterly brushstrokes, radiant golden sunbeams "
            "breaking through dramatic clouds, warm amber and ancient earth tones, heroic cinematic composition, "
            "authentic ancient Middle Eastern robes and sandals, epic storybook realism, vertical 9:16 framing, "
            "clean proportions, no text, no letters, no watermark"
        ),
    ),
    "realista": VisualStylePreset(
        key="realista",
        label="Cinema Bíblico Ultrarrealista",
        llm_guidance=(
            "Estilo visual escolhido: CINEMA BÍBLICO ULTRARREALISTA (live-action de alto orçamento). "
            "Prefira planos abertos, planos médios e ângulos épicos (wide shot, medium shot, low-angle shot), "
            "mostrando o cenário antigo, roupas de linho/lã, multidões ou natureza dramática. "
            "Evite close-ups extremos de mãos ou rostos muito colados na câmera."
        ),
        prompt_suffix=(
            "epic live-action biblical feature film still, shot on ARRI Alexa 65mm anamorphic lens, "
            "golden volumetric divine sunlight, authentic ancient Middle Eastern linen robes and stone architecture, "
            "dramatic atmospheric depth, crisp natural details, cinema color grading, vertical 9:16 framing, "
            "no modern objects, no text, no watermark"
        ),
    ),
    "3d": VisualStylePreset(
        key="3d",
        label="Animação 3D Cinematográfica (Pixar / DreamWorks)",
        llm_guidance=(
            "Estilo visual escolhido: ANIMAÇÃO 3D CINEMATOGRÁFICA moderna (estilo Pixar / DreamWorks). "
            "Descreva personagens expressivos e estilizados, cenários épicos detalhados, iluminação quente "
            "com raios de luz e partículas douradas no ar, mantendo consistência visual entre todas as cenas."
        ),
        prompt_suffix=(
            "high-budget 3D animated biblical feature film still in modern Pixar and DreamWorks style, "
            "expressive stylized characters with clean crisp faces and eyes, warm golden rim lighting, "
            "volumetric sunbeams and glowing dust particles, rich cloth textures, vibrant cinema palette, "
            "Unreal Engine 5 render quality, vertical 9:16 composition, no text, no watermark"
        ),
    ),
    "pintura": VisualStylePreset(
        key="pintura",
        label="Pintura Épica / Arte Clássica Dramática",
        llm_guidance=(
            "Estilo visual escolhido: PINTURA A ÓLEO ÉPICA DRAMÁTICA (estilo Caravaggio / Rembrandt com concept art). "
            "Descreva composições monumentais com forte contraste claro-escuro, raios celestiais dourados "
            "rompendo nuvens ou sombras e atmosfera solene de obra de museu."
        ),
        prompt_suffix=(
            "masterpiece epic oil painting in dramatic chiaroscuro style of Caravaggio and Rembrandt "
            "blended with modern cinematic concept art, radiant dramatic light rays cutting through deep shadows, "
            "rich brushwork, monumental vertical 9:16 composition, no text, no watermark"
        ),
    ),
    "3d_sombrio": VisualStylePreset(
        key="3d_sombrio",
        label="3D Sombrio (Coraline / Tim Burton Dark)",
        llm_guidance=(
            "Estilo visual escolhido: ANIMAÇÃO 3D SOMBRIA E ATMOSFÉRICA (estilo Coraline / Tim Burton / Pixar Dark). "
            "Descreva personagens 3D estilizados com olhos expressivos e sombras profundas, cenários sinistros com "
            "neblina fria, iluminação azul-meia-noite e lampejos âmbar/vermelho, mantendo o protagonista idêntico nas cenas."
        ),
        prompt_suffix=(
            "dark eerie 3D animated horror feature film still in Coraline and Tim Burton dark Pixar style, "
            "stylized 3D character with expressive haunted eyes, moody midnight blue fog and flickering amber shadows, "
            "atmospheric cinematic lighting, Octane 3D render, vertical 9:16 composition, no text, no watermark"
        ),
    ),
    "terror_gotico": VisualStylePreset(
        key="terror_gotico",
        label="Terror Gótico / Dark Fantasy",
        llm_guidance=(
            "Estilo visual escolhido: TERROR GÓTICO / DARK FANTASY CINEMATOGRÁFICO. "
            "Descreva mansões antigas, corredores escuros, névoa espessa, luz de vela ou luar pálido, "
            "silhuetas inquietantes e contrastes profundos de sombra e terror psicológico (sem gore explícito)."
        ),
        prompt_suffix=(
            "cinematic gothic dark horror fantasy art, eerie moonlit fog, oppressive deep shadows, "
            "flickering candlelight, haunting atmospheric mystery, unsettling surreal mood, "
            "chiaroscuro dark teal and crimson accents, vertical 9:16 composition, no text, no watermark"
        ),
    ),
    "noir": VisualStylePreset(
        key="noir",
        label="Cinema Noir / Suspense & Mistério",
        llm_guidance=(
            "Estilo visual escolhido: CINEMA NOIR / DOCUMENTÁRIO DE SUSPENSE E MISTÉRIO (estilo filme investigativo). "
            "Descreva ruas chuvosas à noite, luzes de poste cortando a névoa, escritórios antigos, arquivos misteriosos, "
            "sombras dramáticas e enquadramentos tensos de thriller cinematográfico."
        ),
        prompt_suffix=(
            "moody neo-noir suspense thriller film still, rain-slicked shadows, dramatic volumetric streetlights "
            "cutting through cold mist, deep cinematic contrast, muted teal and warm amber accents, "
            "35mm cinema lens depth of field, vertical 9:16 framing, no text, no watermark"
        ),
    ),
}


def get_visual_style(style_key: str) -> VisualStylePreset:
    cleaned = (style_key or "3d").strip().lower()
    if cleaned not in VISUAL_STYLES:
        valid = ", ".join(VISUAL_STYLES.keys())
        raise ValueError(f"Estilo visual inválido '{style_key}'. Use um de: {valid}")
    return VISUAL_STYLES[cleaned]
