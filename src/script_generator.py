from __future__ import annotations

import json
import random
import re
import time
import unicodedata
from pathlib import Path
from typing import Any

import requests

from src.config import AppConfig
from src.models import Scene, VideoScript
from src.profiles import (
    NICHE_CTAS_BY_LANG,
    NICHE_HASHTAGS_BY_LANG,
    get_language_meta,
    normalize_language,
)
from src.styles import VisualStylePreset, get_visual_style


# 40 histórias bíblicas de alto impacto (clássicos + tesouros menos conhecidos) com referências
BIBLICAL_TOPICS: list[str] = [
    # Clássicos épicos
    "Daniel na cova dos leões (Daniel 6:16-23)",
    "Davi e o gigante Golias no vale de Elá (1 Samuel 17:40-50)",
    "Moisés abrindo o Mar Vermelho diante do exército do faraó (Êxodo 14:13-29)",
    "Jonas e o grande peixe nas profundezas do mar (Jonas 1:15-2:10)",
    "Jesus acalmando a tempestade no mar da Galileia (Marcos 4:35-41)",
    "A coragem da rainha Ester diante do rei Assuero (Ester 4:14-5:3)",
    "José vendido pelos irmãos até se tornar governador do Egito (Gênesis 37:28-41:41)",
    "Elias e o fogo do céu no Monte Carmelo (1 Reis 18:30-39)",
    "Sadraque, Mesaque e Abednego na fornalha ardente (Daniel 3:16-27)",
    "Noé construindo a arca sob zombaria antes do grande dilúvio (Gênesis 6:14-7:16)",
    "A pesca maravilhosa de Pedro após uma noite inteira sem nada (Lucas 5:4-11)",
    "A parábola do bom samaritano na estrada perigosa para Jericó (Lucas 10:30-37)",
    "Jesus multiplicando cinco pães e dois peixes para a multidão (Mateus 14:15-21)",
    "A queda das muralhas de Jericó sob o comando de Josué (Josué 6:12-20)",
    "Pedro andando sobre as águas ao encontro de Jesus (Mateus 14:25-33)",
    "O filho pródigo e o abraço inesperado do pai (Lucas 15:11-24)",
    "Gideão e os trezentos soldados com tochas e cântaros (Juízes 7:7-22)",
    "A cura do cego Bartimeu clamando à beira do caminho em Jericó (Marcos 10:46-52)",
    "A fé de Abraão e o cordeiro provido no monte Moriá (Gênesis 22:6-14)",
    "A ressurreição de Lázaro após quatro dias no sepulcro (João 11:38-44)",
    "Paulo e Silas louvando na prisão durante o terremoto à meia-noite (Atos 16:25-34)",
    "A fidelidade de Rute e Noemi nos campos de Belém (Rute 1:16-2:12)",
    "A viúva de Sarepta e a botija de azeite que não acabou (1 Reis 17:8-16)",
    "Jesus lavando os pés dos discípulos na última ceia (João 13:4-15)",
    # Histórias menos conhecidas e cinematográficas de altíssimo impacto
    "Benaia enfrentando um leão dentro de uma cova em um dia de neve (2 Samuel 23:20)",
    "Os quatro leprosos às portas de Samaria descobrindo o acampamento vazio (2 Reis 7:3-10)",
    "Elias exausto debaixo do zimbro ouvindo Deus na brisa suave (1 Reis 19:4-13)",
    "Eliseu abrindo os olhos do servo para ver os carros de fogo em Dotã (2 Reis 6:15-17)",
    "A sabedoria de Abigail impedindo um derramamento de sangue diante de Davi (1 Samuel 25:18-35)",
    "Mefibosete, o príncipe esquecido convidado para a mesa do rei Davi (2 Samuel 9:1-13)",
    "Naamã, o general sírio curado da lepra ao mergulhar no rio Jordão (2 Reis 5:1-14)",
    "A mulher com fluxo de sangue tocando a orla do manto de Jesus (Marcos 5:25-34)",
    "Jônatas e seu escudeiro escalando o desfiladeiro contra a guarnição filisteia (1 Samuel 14:6-15)",
    "O profeta Eliseu e o machado de ferro que flutuou nas águas do Jordão (2 Reis 6:1-7)",
    "A reconstrução dos muros de Jerusalém por Neemias com espada e colher de pedreiro (Neemias 4:14-21)",
    "Jacó lutando com o anjo até o romper da aurora em Peniel (Gênesis 32:24-30)",
    "O centurião romano cuja fé surpreendeu o próprio Jesus (Mateus 8:5-13)",
    "A fé de Raabe escondendo os espias e pendurando o cordão escarlate em Jericó (Josué 2:1-21)",
    "A coragem da juíza Débora e a vitória no rio Quisom (Juízes 4:4-16)",
    "Zaqueu subindo na figueira brava para enxergar Jesus em Jericó (Lucas 19:1-10)",
]


NARRATIVE_ANGLES: list[dict[str, str]] = [
    {
        "name": "In Media Res (Começo no Clímax)",
        "instruction": (
            "ABORDAGEM NARRATIVA — IN MEDIA RES: Comece a Cena 1 exatamente no segundo mais tenso e dramático "
            "da história (no meio da tempestade, do confronto ou do perigo iminente), prendendo a atenção de imediato. "
            "Na Cena 2, volte brevemente para explicar como o personagem chegou ali, e então siga até a virada e a lição final."
        ),
        "instruction_en": (
            "NARRATIVE ANGLE — IN MEDIA RES: Open Scene 1 at the single most tense, dramatic second of the story "
            "(in the middle of the storm, confrontation, or immediate danger) to lock attention instantly. "
            "In Scene 2, briefly step back to show how the protagonist ended up there, then drive toward the climax and payoff."
        ),
    },
    {
        "name": "Contexto Histórico Oculto",
        "instruction": (
            "ABORDAGEM NARRATIVA — CONTEXTO HISTÓRICO OCULTO: Enriqueça a história com detalhes culturais, geográficos "
            "ou históricos reais do Oriente Médio antigo (costumes da época, peso real das leis, distância, clima ou simbolismo) "
            "que revelam um significado profundo que quase ninguém percebe numa leitura superficial."
        ),
        "instruction_en": (
            "NARRATIVE ANGLE — HIDDEN CONTEXT: Enrich the story with vivid historical, cultural, geographic, or psychological details "
            "(real customs, stakes, setting, weather, or symbolism) that reveal a deeper meaning almost everyone misses at first glance."
        ),
    },
    {
        "name": "Vulnerabilidade e Humanidade",
        "instruction": (
            "ABORDAGEM NARRATIVA — VULNERABILIDADE E HUMANIDADE: Mostre o lado profundamente humano do personagem bíblico "
            "— seu medo real, cansaço, dúvida, solidão ou sentimento de incapacidade — antes de revelar como a graça "
            "e o poder de Deus atuaram justamente na sua fraqueza."
        ),
        "instruction_en": (
            "NARRATIVE ANGLE — HUMAN VULNERABILITY: Reveal the deeply human side of the protagonist — real fear, exhaustion, "
            "doubt, isolation, or feeling overwhelmed — before showing the turning point that changed everything."
        ),
    },
    {
        "name": "Paradoxo e Estratégia Improvável",
        "instruction": (
            "ABORDAGEM NARRATIVA — PARADOXO E ESTRATÉGIA IMPROVÁVEL: Destaque o contraste chocante entre a lógica humana "
            "e o agir de Deus — mostrando por que o plano, a pessoa ou o recurso escolhido parecia absurdo aos olhos do mundo, "
            "mas foi exatamente o instrumento do milagre."
        ),
        "instruction_en": (
            "NARRATIVE ANGLE — UNLIKELY PARADOX: Highlight the shocking contrast between ordinary expectations and what actually "
            "happened — showing why the choice, person, or twist seemed impossible at first, yet proved decisive."
        ),
    },
    {
        "name": "Ponto de Vista de Quem Presenciou",
        "instruction": (
            "ABORDAGEM NARRATIVA — TESTEMUNHA OCULAR: Narre de forma altamente sensorial e imersiva, colocando o espectador "
            "como se estivesse ali no meio da cena observando tudo de perto — o silêncio tenso, os rostos ao redor, o som "
            "do vento ou da multidão e o espanto de quem presenciou o impossível acontecer."
        ),
        "instruction_en": (
            "NARRATIVE ANGLE — EYEWITNESS IMMERSION: Narrate with vivid sensory immersion, placing the viewer right inside "
            "the scene — the tense silence, the faces in the room, the sound of the wind or crowd, and the awe of witnessing it firsthand."
        ),
    },
]


HOOK_FORMULAS: list[dict[str, str]] = [
    {
        "name": "Choque e Contraste",
        "instruction": (
            "FÓRMULA DO GANCHO (0–2.5 SEGUNDOS) — CHOQUE BRUTAL: "
            "A PRIMEIRA frase da Cena 1 deve ter ENTRE 6 E 11 PALAVRAS e abrir direto com um fato extremo, "
            "número chocante ou contraste impossível — sem introdução nem descrição de cenário "
            "(ex.: 'Ele pulou sozinho numa cova congelada para encarar um leão faminto.' ou "
            "'Três homens entraram numa fornalha acesa — e saíram sem nenhum arranhão.'). "
            "A SEGUNDA frase deve abrir um loop de curiosidade irresistível sobre o que aconteceu em seguida."
        ),
        "instruction_en": (
            "OPENING HOOK FORMULA (0–2.5 SECONDS) — BRUTAL SHOCK & CONTRAST: "
            "The VERY FIRST sentence of Scene 1 must be ONLY 6 to 11 words and hit immediately with an extreme fact, "
            "shocking number, or impossible contrast—zero throat-clearing, zero scenery setup "
            "(e.g., 'He jumped alone into a frozen pit to face a starving lion.' or "
            "'Three men walked into a white-hot furnace—and left without a single burn.'). "
            "The SECOND sentence must open an irresistible curiosity loop."
        ),
    },
    {
        "name": "Verdade Oculta",
        "instruction": (
            "FÓRMULA DO GANCHO (0–2.5 SEGUNDOS) — VERDADE OCULTA / QUEBRA DE PADRÃO: "
            "A PRIMEIRA frase da Cena 1 deve ter ENTRE 6 E 11 PALAVRAS e derrubar o que todo mundo acha que sabe, "
            "apontando um detalhe escondido ou chocante "
            "(ex.: 'Davi não pegou cinco pedras por medo de errar o alvo.' ou "
            "'Quase ninguém percebe o detalhe assustador escondido nessa passagem.'). "
            "A SEGUNDA frase promete a revelação sem entregar o final ainda."
        ),
        "instruction_en": (
            "OPENING HOOK FORMULA (0–2.5 SECONDS) — HIDDEN TRUTH / PATTERN INTERRUPT: "
            "The VERY FIRST sentence of Scene 1 must be ONLY 6 to 11 words and shatter what everyone assumes, "
            "pointing to an overlooked, shocking detail "
            "(e.g., 'David did not pick five stones because he might miss.' or "
            "'Almost everyone misses the chilling detail hidden inside this story.'). "
            "The SECOND sentence locks in the curiosity gap without spoiling the ending."
        ),
    },
    {
        "name": "Decisão Impensável",
        "instruction": (
            "FÓRMULA DO GANCHO (0–2.5 SEGUNDOS) — DECISÃO IMPENSÁVEL / PROIBIÇÃO MORTAL: "
            "A PRIMEIRA frase da Cena 1 deve ter ENTRE 6 E 11 PALAVRAS e jogar o espectador direto numa ordem absurda, "
            "lei mortal ou escolha suicida que desafia toda lógica "
            "(ex.: 'O rei decretou pena de morte para quem orasse. Ele abriu a janela.' ou "
            "'O elevador parou num andar que não existe na planta do prédio.'). "
            "A SEGUNDA frase mostra a consequência imediata que prende o espectador."
        ),
        "instruction_en": (
            "OPENING HOOK FORMULA (0–2.5 SECONDS) — UNTHINKABLE CHOICE / DEADLY RULE: "
            "The VERY FIRST sentence of Scene 1 must be ONLY 6 to 11 words and drop the viewer straight into a deadly rule "
            "or unthinkable choice that defies all logic "
            "(e.g., 'The king made prayer punishable by death. He opened his window anyway.' or "
            "'The elevator stopped on a floor that does not exist on the blueprints.'). "
            "The SECOND sentence escalates the immediate stakes."
        ),
    },
    {
        "name": "Segundos Antes do Fim",
        "instruction": (
            "FÓRMULA DO GANCHO (0–2.5 SEGUNDOS) — SEGUNDOS ANTES DO PONTO SEM RETORNO: "
            "A PRIMEIRA frase da Cena 1 deve ter ENTRE 6 E 11 PALAVRAS e começar literalmente no segundo em que a tragédia "
            "ou execução está prestes a acontecer "
            "(ex.: 'A espada já estava no alto quando uma voz cortou o céu.' ou "
            "'A porta da arca foi trancada por fora — e os risos pararam na hora.'). "
            "A SEGUNDA frase congela a tensão e faz o espectador precisar descobrir como tudo mudou."
        ),
        "instruction_en": (
            "OPENING HOOK FORMULA (0–2.5 SECONDS) — SECONDS BEFORE THE POINT OF NO RETURN: "
            "The VERY FIRST sentence of Scene 1 must be ONLY 6 to 11 words and start at the exact second disaster "
            "or execution is about to strike "
            "(e.g., 'The blade was already raised when a voice split the sky.' or "
            "'The ark door slammed shut from the outside—and the laughter died instantly.'). "
            "The SECOND sentence freezes the tension so the viewer cannot scroll away."
        ),
    },
    {
        "name": "Confronto Impossível",
        "instruction": (
            "FÓRMULA DO GANCHO (0–2.5 SEGUNDOS) — CONFRONTO DESIGUAL / DUELO IMPOSSÍVEL: "
            "A PRIMEIRA frase da Cena 1 deve ter ENTRE 6 E 11 PALAVRAS e colocar o fraco contra o impossível com fato concreto "
            "(ex.: 'Um exército inteiro fugiu de um gigante. Só um garoto correu pra cima dele.' ou "
            "'Quatro homens condenados marcharam sozinhos contra um império armado.'). "
            "A SEGUNDA frase eleva o absurdo da situação e abre a curiosidade do desfecho."
        ),
        "instruction_en": (
            "OPENING HOOK FORMULA (0–2.5 SECONDS) — IMPOSSIBLE SHOWDOWN: "
            "The VERY FIRST sentence of Scene 1 must be ONLY 6 to 11 words pitting the underdog against impossible odds "
            "with concrete stakes "
            "(e.g., 'An entire army ran from a giant. One boy ran straight at him.' or "
            "'Four condemned outcasts walked alone into an empire’s war camp.'). "
            "The SECOND sentence amplifies why survival seemed impossible."
        ),
    },
    {
        "name": "Virada Inexplicável",
        "instruction": (
            "FÓRMULA DO GANCHO (0–2.5 SEGUNDOS) — ANOMALIA / EVENTO INEXPLICÁVEL: "
            "A PRIMEIRA frase da Cena 1 deve ter ENTRE 6 E 11 PALAVRAS e abrir direto no acontecimento sobrenatural ou bizarro "
            "sem explicar ainda o porquê "
            "(ex.: 'Ele estava morto atrás de uma pedra há quatro dias — até ouvir o próprio nome.' ou "
            "'À meia-noite, o chão da prisão tremeu e todas as correntes caíram juntas.'). "
            "A SEGUNDA frase transforma o choque em mistério irresistível."
        ),
        "instruction_en": (
            "OPENING HOOK FORMULA (0–2.5 SECONDS) — UNEXPLAINED ANOMALY: "
            "The VERY FIRST sentence of Scene 1 must be ONLY 6 to 11 words and open straight on an impossible or eerie event "
            "without explaining how yet "
            "(e.g., 'He was dead behind a sealed stone for four days—until his name echoed outside.' or "
            "'At midnight, the prison floor shook and every single chain unlocked at once.'). "
            "The SECOND sentence turns the shock into an irresistible mystery."
        ),
    },
]


CTA_VARIATIONS: list[str] = [
    "Se essa passagem fortaleceu a sua fé, siga o canal para mais histórias bíblicas como essa todos os dias.",
    "Ainda existem muitas histórias pouco conhecidas na Bíblia que vão te surpreender — siga o canal para não perder a próxima.",
    "Salve este vídeo para os dias difíceis e siga o canal para acompanhar uma nova história de fé a cada episódio.",
    "Envie para alguém que precisa ouvir essa palavra hoje e siga o canal para mais histórias das Escrituras.",
    "Me conte nos comentários o que mais tocou você nessa passagem e siga o canal para mais histórias como essa.",
]


def _normalize_text(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", (text or "").strip().lower())
    without_accents = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", without_accents).strip()


def _extract_reference_from_topic(topic_entry: str) -> str:
    match = re.search(r"\(([^()]+)\)\s*$", topic_entry.strip())
    return match.group(1).strip() if match else ""


def _strip_reference_from_topic(topic_entry: str) -> str:
    return re.sub(r"\s*\([^()]+\)\s*$", "", topic_entry.strip()).strip()


def _normalize_reference(ref: str) -> str:
    cleaned = _normalize_text(ref)
    return re.sub(r"[^a-z0-9:]", "", cleaned)


def _pick_cta_for_config(config: AppConfig | None, explicit_cta: str | None = None) -> str:
    if explicit_cta:
        raw_cta = explicit_cta
    else:
        custom_ctas = list(getattr(config, "cta_examples", []) or []) if config else []
        if custom_ctas:
            raw_cta = random.choice(custom_ctas)
        else:
            lang = normalize_language(getattr(config, "language", "pt-BR") if config else "pt-BR")
            niche_key = (getattr(config, "niche_key", "biblico") if config else "biblico").strip().lower()
            localized = NICHE_CTAS_BY_LANG.get(lang, {}).get(niche_key)
            if localized:
                raw_cta = random.choice(localized)
            else:
                raw_cta = random.choice(CTA_VARIATIONS)
    try:
        return raw_cta.format(channel="o canal")
    except Exception:
        return raw_cta


def _generate_fresh_topic_with_gemini(
    excluded_entries: list[str],
    config: AppConfig,
) -> str | None:
    """Quando os temas base já foram usados (ou em nicho livre), pede ao Gemini um tema inédito no idioma do canal."""
    if not config.gemini_api_key:
        return None

    from google import genai
    from google.genai import types

    client = genai.Client(api_key=config.gemini_api_key)
    lang = normalize_language(getattr(config, "language", "pt-BR"))
    lang_meta = get_language_meta(lang)
    lang_name = lang_meta["llm_name"]
    exclusion_block = "\n".join(f"- {item}" for item in excluded_entries[:40]) or "- (none yet)"
    niche_key = (getattr(config, "niche_key", "biblico") or "biblico").strip().lower()
    niche_desc = (getattr(config, "niche_description", "") or "").strip()

    if lang != "pt-BR":
        if niche_key == "biblico":
            prompt = (
                f"Suggest ONE real, compelling, cinematic Bible story or passage (preferably lesser-known, "
                f"from the Old or New Testament) for a high-retention vertical short video in {lang_name}.\n\n"
                "DO NOT repeat any of the topics or Bible references below:\n"
                f"{exclusion_block}\n\n"
                f"Return ONLY ONE line written in {lang_name} in this exact format: Short story title (Book Chapter:Verses)\n"
                "Example: Elisha purifying the bitter waters of Jericho (2 Kings 2:19-22)"
            )
        else:
            prompt = (
                f"You are creating viral ideas for a vertical short-form video channel (Shorts/TikTok/Reels) in {lang_name}.\n"
                f"CHANNEL NICHE ({niche_key}): {niche_desc or niche_key}\n\n"
                f"Suggest ONE highly engaging, original, visually cinematic story premise written in {lang_name} "
                "(1 concise sentence, no quotes, no numbering).\n\n"
                "DO NOT repeat any of the topics below:\n"
                f"{exclusion_block}\n\n"
                f"Return ONLY ONE line in {lang_name}."
            )
    elif niche_key == "biblico":
        prompt = (
            "Sugira UMA única história ou passagem bíblica real, marcante e cinematográfica (de preferência menos óbvia, "
            "do Antigo ou Novo Testamento) para um vídeo curto de alto impacto em Português do Brasil.\n\n"
            "NÃO repita nenhum dos temas ou referências bíblicas abaixo:\n"
            f"{exclusion_block}\n\n"
            "Retorne APENAS uma linha no formato exato: Titulo curto da historia (Livro Capitulo:Versiculos)\n"
            "Exemplo: O profeta Eliseu purificando as águas amargas de Jericó (2 Reis 2:19-22)"
        )
    else:
        prompt = (
            f"Você está criando ideias virais para um canal de vídeos curtos verticais (Shorts/TikTok/Reels) em Português do Brasil.\n"
            f"NICHO DO CANAL ({niche_key}): {niche_desc or niche_key}\n\n"
            "Sugira UM único tema ou premissa de história altamente envolvente, original e visualmente cinematográfica "
            "para esse nicho (1 frase curta e direta, sem aspas, sem numeração).\n\n"
            "NÃO repita nenhum dos temas abaixo:\n"
            f"{exclusion_block}\n\n"
            "Retorne APENAS uma linha com o tema escolhido."
        )

    model_candidates: list[str] = [config.gemini_model]
    for fb in ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.8-flash", "gemini-3.5-flash"):
        if fb not in model_candidates:
            model_candidates.append(fb)

    for model_name in model_candidates:
        try:
            resp = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(temperature=0.95),
            )
            raw = (resp.text or "").strip()
            if not raw:
                continue
            first_line = raw.splitlines()[0].strip().strip("-*\"' ")
            if len(first_line) >= 10:
                return first_line
        except Exception:
            continue
    return None


def _build_system_prompt(
    style: VisualStylePreset,
    target_duration: int,
    narrative_angle: dict[str, str] | None = None,
    cta_variation: str | None = None,
    hook_formula: dict[str, str] | None = None,
    channel_name: str = "Contos Religiosos",
    config: AppConfig | None = None,
    source_text: str | None = None,
) -> str:
    angle = narrative_angle or random.choice(NARRATIVE_ANGLES)
    hook = hook_formula or random.choice(HOOK_FORMULAS)
    niche_key = (getattr(config, "niche_key", "biblico") if config else "biblico").strip().lower()
    lang = normalize_language(getattr(config, "language", "pt-BR") if config else "pt-BR")
    lang_meta = get_language_meta(lang)
    lang_name = lang_meta["llm_name"]
    cta = _pick_cta_for_config(config, cta_variation)

    target_words = max(165, int(target_duration * 2.35))
    words_per_scene_min = max(27, target_words // 6 - 3)
    words_per_scene_max = max(36, target_words // 6 + 6)
    has_source = bool((source_text or "").strip())

    # Prompt nativo internacional para canais em Inglês (en-US) ou Espanhol (es-ES)
    if lang != "pt-BR":
        hook_en = hook.get("instruction_en") or hook["instruction"]
        angle_en = angle.get("instruction_en") or angle["instruction"]
        fallback_tags = NICHE_HASHTAGS_BY_LANG.get(lang, {}).get(niche_key) or ["#stories", "#shorts", "#viral"]
        default_tags = list(getattr(config, "default_hashtags", []) or []) if config else []
        tags_json = json.dumps((default_tags or fallback_tags)[:5], ensure_ascii=False)
        show_badge = bool(getattr(config, "show_top_badge", niche_key == "biblico")) if config else (niche_key == "biblico")

        if niche_key != "biblico" or has_source:
            niche_desc = (
                (getattr(config, "niche_description", "") if config else "").strip()
                or "High-retention cinematic short stories."
            )
            tone_desc = (
                (getattr(config, "tone_instructions", "") if config else "").strip()
                or f"Engaging, cinematic storytelling written natively in {lang_name}."
            )
            tone_desc = re.sub(r"\bem\s+portugu[êe]s(?:\s+do\s+brasil)?\b", f"in {lang_name}", tone_desc, flags=re.IGNORECASE)
            badge_rule = (
                f'4. In "bible_reference", write a short impactful top-badge label in {lang_name} (max 24 chars, e.g., "CASE #07", "ATLANTIC • 1872", or work/passage reference).'
                if show_badge
                else '4. Leave "bible_reference" as an empty string "" (this channel does not display a top badge).'
            )
            source_rule = (
                f"\nSTORY SUMMARY / ADAPTATION MODE ACTIVE:\n"
                f"- The user provided a source story/text below (it may be in any language).\n"
                f"- Faithfully adapt and summarize it into 6 cinematic scenes written natively in {lang_name}, keeping the key events, "
                f"main characters, and twist/ending while elevating pacing, opening hook, and visual impact.\n"
                if has_source
                else ""
            )
            return f"""You are an award-winning vertical short-film scriptwriter specializing in ultra-high-retention cinematic storytelling for TikTok, YouTube Shorts, and Instagram Reels.

OUTPUT LANGUAGE REQUIREMENT (STRICT):
- Write 100% of "title", "bible_reference", "description", "hashtags", and every scene's "narration" natively and idiomatically in {lang_name}.
- Even if the prompt topic or channel notes contain Portuguese text, translate and adapt everything naturally into {lang_name} (zero Portuguese words in narration/title/description/hashtags).
- Keep "character_anchor", "image_prompt", and "stock_query" strictly in English for AI image generation.

CHANNEL NICHE & GUIDELINES ({niche_key.upper()}):
{niche_desc}

NARRATION TONE & PACING:
{tone_desc}
{source_rule}
RETENTION TARGET:
Write an immersive, cinematic narration that EXCEEDS 62 seconds of spoken audio (target duration {target_duration} seconds — around {target_words} spoken words in total, evenly spread across 6 scenes).

{hook_en}

{angle_en}

MANDATORY ART DIRECTION:
{style.llm_guidance}

STRICT PROHIBITIONS (NEVER USE):
- NEVER open with greetings, channel intros ("Hello, welcome to...") or tired AI clichés like "What would you do if", "Everything seemed", "Did you know", "Once upon a time", "Today we are going to talk about", "Get ready to hear", "¿Sabías que", or "Había una vez".
- NEVER open Scene 1 Sentence 1 with weather, scenery, sky, dust, night atmosphere, or vague poetic prose (BAD: "The sky was terribly blue...", "In a dark quiet night...", "Dust covered the valley..."). Hit the viewer with raw action, concrete danger, or an impossible fact in the VERY FIRST 4 WORDS!
- NEVER mention any channel name or @handle in the narration — close naturally using only the generic follow-the-channel invitation below.
- NEVER put emojis, asterisks, stage directions, or internal scene labels inside "narration".
- NEVER depict explicit graphic gore or policy-violating violence (for horror, focus on psychological dread, suspense, atmosphere, and chills).

GOLDEN RULE FOR THE FIRST 3 SECONDS (SCROLL-STOPPER HOOK):
- Scene 1 Sentence 1 MUST be punchy, concrete, and ONLY 6 to 11 words (spoken in under 2.5 seconds). Put the shock, concrete number, threat, or unthinkable act immediately up front.
- Scene 1 Sentence 2 MUST open a sharp curiosity loop (making the viewer NEED to see why or how it ends, without spoiling the twist yet).
- Scene 1's "image_prompt" MUST depict a high-tension, dramatic visual freeze-frame of that exact hook moment (never a dull passive standing pose).

MANDATORY RULES:
1. Return ONLY a valid JSON object with no extra text outside the JSON.
2. Stay 100% faithful to the channel niche, mood, and {lang_name} native phrasing.
3. Create EXACTLY 6 well-developed scenes (each scene MUST have {words_per_scene_min} to {words_per_scene_max} words in "narration", 2 to 3 complete sentences — totaling at least {target_words} words overall):
   - Scene 1 (SCROLL-STOPPER HOOK): Sentence 1 = razor-sharp 6–11 word shock/contrast following the OPENING HOOK FORMULA; Sentence 2–3 = immediate curiosity loop + high-stakes setup pulling the viewer straight in.
   - Scene 2: Build the setting, mystery, stakes, or rising tension.
   - Scene 3: Turning point / complication — something unexpected shifts everything.
   - Scene 4: Dramatic climax — peak emotional impact, dread, or revelation with vivid sensory detail.
   - Scene 5: Immediate aftermath / twist / striking consequence.
   - Scene 6 (Payoff, Reflection or Final Twist + CTA): Deliver a memorable closing line fitting the niche and finish naturally (in {lang_name}, without speaking any channel name) with this call to action: "{cta}"
{badge_rule}
5. In "character_anchor", write in ENGLISH a crisp, concrete 18 to 32 word visual ID of the protagonist matching the story era/niche (exact age, gender, skin tone, hair color and style, facial hair if any, exact main clothing colors and silhouette, and signature prop). Avoid vague adjectives.
6. In each scene, set "has_protagonist" to true if that protagonist is visible in the shot, or false if the shot shows only an empty setting, an object, another character alone, or the atmospheric Scene 6 closing shot.
7. In each "image_prompt", write in ENGLISH a concrete cinematic visual description (25 to 45 words) portraying THAT exact scene:
   - Start directly with the subject and action in the setting (do NOT repeat generic framing boilerplate).
   - Whenever "has_protagonist" is true, directly write the protagonist's key physical traits and exact clothing colors from "character_anchor" inside the sentence — NEVER write the literal words "character_anchor" or "from character_anchor"!
   - In SCENE 6, describe a striking atmospheric closing shot matching the niche mood (usually "has_protagonist": false).
   - NO text, letters, logos, or watermarks in the image.
8. In "stock_query", provide 2 to 3 simple ENGLISH keywords describing the environment.

EXACT JSON FORMAT:
{{
  "title": "Magnetic video title in {lang_name} (max 60 characters)",
  "bible_reference": "",
  "character_anchor": "Weathered 38-year-old night watchman with pale tired face, short dark graying hair, stubble, wearing a dark navy wool uniform jacket with brass buttons and carrying a vintage metal flashlight",
  "description": "Short engaging description in {lang_name} for TikTok/Shorts/Reels",
  "hashtags": {tags_json},
  "scenes": [
    {{
      "narration": "The elevator stopped on a floor that does not exist. When the doors slid open, the watchman heard his own name whispered from inside the dark.",
      "has_protagonist": true,
      "image_prompt": "A weathered 38-year-old night watchman with short dark graying hair in a dark navy wool uniform jacket shining his vintage metal flashlight down a fog-filled stone hallway, eerie moonlight through tall windows",
      "stock_query": "dark misty street"
    }}
  ]
}}
"""

        return f"""You are an award-winning vertical short-film scriptwriter specializing in ultra-high-retention cinematic BIBLE STORIES for TikTok, YouTube Shorts, and Instagram Reels.

OUTPUT LANGUAGE REQUIREMENT (STRICT):
- Write 100% of "title", "bible_reference", "description", "hashtags", and every scene's "narration" natively, reverently, and idiomatically in {lang_name}.
- Even if the input topic is written in Portuguese, translate and adapt it completely into natural {lang_name} (including the Scripture book name in "bible_reference", e.g., "2 Samuel 23:20", "Genesis 22:6-14", "1 Kings 18:30-39"). Zero Portuguese words in narration, title, description, or hashtags!
- Keep "character_anchor", "image_prompt", and "stock_query" strictly in English for AI image generation.

RETENTION TARGET:
Write a deep, moving, cinematic narration that EXCEEDS 62 seconds of spoken audio (target duration {target_duration} seconds — around {target_words} spoken words in total, well distributed across 6 scenes).

{hook_en}

{angle_en}

MANDATORY ART DIRECTION:
{style.llm_guidance}

STRICT PROHIBITIONS (NEVER USE):
- NEVER open with greetings, channel intros ("Hello, welcome to...") or tired AI clichés like "What would you do if", "Everything seemed", "Did you know", "In the Bible there is", "Today we are going to talk about", "Once upon a time", "Get ready to learn", "¿Sabías que", or "En la Biblia existe".
- NEVER open Scene 1 Sentence 1 with weather, scenery, sky, dust, or slow literary throat-clearing (BAD: "The sky was clear when Noah...", "Snow fell heavily over the hills..."). Hit the viewer with raw stakes, shock, or a concrete impossible action in the VERY FIRST 4 WORDS!
- NEVER write vague poetic filler — use crisp, vivid, human storytelling that commands attention.
- NEVER include emojis, asterisks, stage directions, or parenthetical verse numbers inside "narration".
- NEVER use "type Amen" and NEVER mention any channel name or @handle in the narration — close naturally using only the invitation below.

GOLDEN RULE FOR THE FIRST 3 SECONDS (SCROLL-STOPPER HOOK):
- Scene 1 Sentence 1 MUST be punchy, concrete, and ONLY 6 to 11 words (spoken in under 2.5 seconds). Put the shock, concrete number, threat, or unthinkable act immediately up front.
- Scene 1 Sentence 2 MUST open a sharp curiosity loop (making the viewer NEED to watch until the end to learn why or how it turned around).
- Scene 1's "image_prompt" MUST capture the peak visual tension of that opening hook (never a dull passive standing pose).

MANDATORY RULES:
1. Return ONLY a valid JSON object with no extra text outside the JSON.
2. Stay historically and scripturally faithful, respectful, inspiring, and family-friendly (no graphic violence or blood).
3. Create EXACTLY 6 well-developed scenes (each scene MUST have {words_per_scene_min} to {words_per_scene_max} words in "narration", 2 to 3 rich complete sentences — totaling at least {target_words} words across the whole script):
   - Scene 1 (SCROLL-STOPPER HOOK): Sentence 1 = razor-sharp 6–11 word shock/contrast following the OPENING HOOK FORMULA; Sentence 2–3 = immediate curiosity loop + vivid stakes locking the viewer in.
   - Scene 2: Deepen the tension, context, or conflict that made the situation humanly impossible.
   - Scene 3: Inner turning point — faith, obedience, courage, or an unexpected strategy in the face of fear.
   - Scene 4: Dramatic climax — the exact moment of God's intervention or deliverance with rich sensory detail.
   - Scene 5: Immediate impact, consequence, and transformation on the protagonist and witnesses.
   - Scene 6 (Reflection & Final Message + CTA): Offer a timeless, heartfelt takeaway for someone watching today, close with a memorable line, and finish naturally (in {lang_name}, without speaking any channel name) with this invitation: "{cta}"
4. In "bible_reference", provide the exact Scripture passage in {lang_name} (e.g., "2 Samuel 23:20").
5. In "character_anchor", write in ENGLISH a crisp, concrete 18 to 32 word visual ID of the protagonist (exact age, gender, skin tone, hair/beard style and color, exact ancient tunic/cloak colors and fabrics, and signature item).
6. In each scene, set "has_protagonist" to true if that protagonist is visible in the shot, or false if the shot focuses only on another character alone, a landscape, or the serene Scene 6 closing view.
7. In each "image_prompt", write in ENGLISH a concrete cinematic visual description (25 to 45 words) portraying THAT exact scene:
   - Whenever "has_protagonist" is true, directly write the protagonist's key physical traits and exact ancient clothing colors inside the sentence — NEVER write the literal words "character_anchor" or "from character_anchor"!
   - In SCENE 6 (Final Message), describe a serene, majestic ancient landscape at dawn or sunset with golden heavenly sunbeams breaking through clouds ("has_protagonist": false).
   - NO text, letters, logos, or modern objects in the image.
8. In "stock_query", provide 2 to 3 simple ENGLISH words describing the environment.

EXACT JSON FORMAT:
{{
  "title": "Magnetic Bible story title in {lang_name} (max 60 characters)",
  "bible_reference": "Book Chapter:Verses",
  "character_anchor": "35-year-old Middle Eastern Hebrew shepherd with warm olive skin, wavy dark brown hair, short trimmed beard, wearing a cream linen tunic under a weathered olive-brown wool cloak with leather belt",
  "description": "Short inspiring description in {lang_name} for TikTok/Shorts/Reels",
  "hashtags": {tags_json},
  "scenes": [
    {{
      "narration": "He jumped alone into a frozen pit to face a starving lion. Every seasoned warrior ran back in terror—yet what happened in the next seconds entered Scripture forever.",
      "has_protagonist": true,
      "image_prompt": "A 35-year-old Hebrew shepherd with short trimmed beard wearing a cream linen tunic and olive-brown wool cloak standing on a rocky desert ridge at sunset, warm golden light rays breaking through storm clouds",
      "stock_query": "ancient desert light"
    }}
  ]
}}
"""

    if niche_key != "biblico" or has_source:
        niche_desc = (
            (getattr(config, "niche_description", "") if config else "").strip()
            or "Histórias curtas cinematográficas de altíssima retenção."
        )
        tone_desc = (
            (getattr(config, "tone_instructions", "") if config else "").strip()
            or "Narração envolvente e cinematográfica em Português do Brasil."
        )
        show_badge = bool(getattr(config, "show_top_badge", False)) if config else False
        default_tags = list(getattr(config, "default_hashtags", []) or ["#historias", "#shorts"]) if config else ["#historias", "#shorts"]
        tags_json = json.dumps(default_tags[:5], ensure_ascii=False)
        badge_rule = (
            '4. No campo "bible_reference", coloque uma etiqueta curta e impactante para o selo do topo (máx. 24 caracteres, ex: "RELATO #07", "ATLÂNTICO • 1872" ou referência da obra/passagem).'
            if show_badge
            else '4. Deixe o campo "bible_reference" como string vazia "" (este canal não usa selo no topo).'
        )
        source_rule = (
            "\nMODO RESUMO / ADAPTAÇÃO DE HISTÓRIA ATIVADO:\n"
            "- O usuário forneceu o texto/história-base na mensagem abaixo.\n"
            "- Adapte e resuma FIELMENTE essa história em 6 cenas cinematográficas, mantendo os acontecimentos reais do texto, "
            "os personagens principais e a reviravolta/desfecho — apenas elevando o ritmo, o gancho inicial e o impacto visual para vídeo vertical.\n"
            if has_source
            else ""
        )
        return f"""Você é um roteirista premiado especialista em vídeos verticais cinematográficos de altíssima retenção (TikTok, YouTube Shorts e Instagram Reels) em Português do Brasil.

NICHO E DIRETRIZES DO CONTEÚDO ({niche_key.upper()}):
{niche_desc}

TOM E RITMO DA NARRAÇÃO:
{tone_desc}
{source_rule}
OBJETIVO DE RETENÇÃO:
Crie uma narração envolvente e cinematográfica que ULTRAPASSE 62 segundos reais de áudio (duração alvo de {target_duration} segundos — escreva cerca de {target_words} palavras faladas no total, bem distribuídas em 6 cenas).

{hook['instruction']}

{angle['instruction']}

DIREÇÃO DE ARTE OBRIGATÓRIA:
{style.llm_guidance}

PROIBIÇÕES ABSOLUTAS (NUNCA USE):
- NUNCA comece o vídeo com cumprimentos, apresentações de canal ("Olá, bem-vindos...") nem com clichês batidos de IA como "O que você faria se...", "Tudo parecia...", "Você sabia que", "Hoje vamos falar sobre", "Era uma vez", "Prepare-se para conhecer" ou "Faltavam poucos passos".
- NUNCA comece a 1ª frase da Cena 1 descrevendo clima, céu, noite, poeira ou cenário lento (RUIM: "O céu estava azul...", "Em uma noite fria...", "A poeira cobria o vale..."). Entregue o choque, o perigo, o número ou a ação impossível JÁ NAS PRIMEIRAS 4 PALAVRAS!
- NUNCA use linguagem abstrata ou poética vazia na abertura (RUIM: "trancaram um destino impossível", "o abismo da desesperança"). Fale direto, concreto e visceral!
- NUNCA fale o nome de nenhum canal nem @handle na narração — no encerramento use no máximo expressões neutras como "para mais histórias como essa".
- NUNCA use emojis, asteriscos, rubricas ou títulos internos dentro de "narration".
- NUNCA gere violência gráfica explícita, gore extremo ou conteúdo que viole políticas do YouTube/TikTok (mesmo no nicho de terror, foque em terror psicológico, suspense, atmosfera e reviravolta!).

REGRA DE OURO DOS PRIMEIROS 3 SEGUNDOS (GANCHO QUE TRAVA O DEDO):
- A PRIMEIRA frase da Cena 1 DEVE ser seca, concreta e ter NO MÁXIMO 6 a 11 palavras (menos de 2,5 segundos falados) — um soco imediato de choque, perigo real ou contraste absurdo.
- A SEGUNDA frase da Cena 1 DEVE abrir um loop de curiosidade irresistível (fazendo quem assiste PRECISAR ficar até o final para descobrir o porquê ou como terminou, sem entregar a virada ainda).
- O "image_prompt" da Cena 1 deve mostrar o instante exato de tensão visual máxima do gancho (nunca alguém parado olhando pro nada).

REGRAS OBRIGATÓRIAS:
1. Retorne APENAS um JSON válido, sem nenhum texto fora do JSON.
2. Siga fielmente o nicho, o clima e o tom do canal descritos acima.
3. Crie EXATAMENTE 6 CENAS bem desenvolvidas (cada cena DEVE ter entre {words_per_scene_min} e {words_per_scene_max} palavras na narração, 2 a 3 frases completas — totalizando pelo menos {target_words} palavras):
   - Cena 1 (GANCHO TRAVA-DEDO): Frase 1 = soco seco de 6 a 11 palavras seguindo a FÓRMULA DO GANCHO; Frases 2–3 = loop de curiosidade imediato + tensão concreta que impede o espectador de pular o vídeo.
   - Cena 2: Construção do cenário, do mistério, do conflito ou da tensão crescente.
   - Cena 3: Complicação / ponto de virada — algo inesperado muda completamente a situação.
   - Cena 4: Clímax dramático — o momento de maior impacto emocional, tensão ou revelação com riqueza sensorial.
   - Cena 5: Consequência imediata / reviravolta ou descoberta marcante.
   - Cena 6 (Desfecho, Reflexão ou Virada Final + CTA): Feche com impacto memorável coerente com o nicho e conclua naturalmente com este convite: "{cta}"
{badge_rule}
5. No campo "character_anchor", defina em INGLÊS uma identidade visual fixa e objetiva (18 a 32 palavras) do protagonista principal coerente com a época/nicho (idade exata, gênero, tom de pele, cabelo/barba, cores e corte exatos da roupa principal e objeto marcante).
6. Em cada cena, defina "has_protagonist": true quando o protagonista aparecer na cena, ou false quando a cena mostrar apenas outro personagem sozinho, um objeto ou uma paisagem/cenário vazio (como na Cena 6).
7. Em cada "image_prompt", escreva em INGLÊS uma descrição visual cinematográfica concreta (25 a 45 palavras) retratando EXATAMENTE aquela cena:
   - Sempre que "has_protagonist" for true, escreva diretamente na frase os traços físicos e as cores exatas da roupa do protagonista — NUNCA escreva as palavras literais "character_anchor" nem "from character_anchor"!
   - Na CENA 6, descreva uma imagem final atmosférica e marcante que combine com o clima do nicho (normalmente "has_protagonist": false, ex.: corredor vazio na neblina no terror, horizonte calmo na autoajuda, arquivo misterioso na mesa no mistério).
   - NÃO coloque texto, letras ou marca d'água na imagem.
8. No campo "stock_query", informe 2 a 3 palavras simples em INGLÊS relacionadas ao ambiente.

FORMATO JSON EXATO:
{{
  "title": "Título magnético do vídeo (até 60 caracteres)",
  "bible_reference": "",
  "character_anchor": "Weathered 38-year-old night watchman with pale tired face, short dark graying hair, stubble, wearing a dark navy wool uniform jacket with brass buttons and carrying a vintage metal flashlight",
  "description": "Descrição envolvente curta para TikTok/Shorts/Reels",
  "hashtags": {tags_json},
  "scenes": [
    {{
      "narration": "O elevador parou num andar que não existe na planta do prédio. Quando a porta abriu sozinha, o vigia ouviu o próprio nome sussurrado lá de dentro.",
      "has_protagonist": true,
      "image_prompt": "A weathered 38-year-old night watchman with short dark graying hair in a dark navy wool uniform jacket shining his vintage metal flashlight down a fog-filled stone hallway, eerie moonlight through tall windows",
      "stock_query": "dark misty street"
    }}
  ]
}}
"""

    return f"""Você é um roteirista premiado especialista em HISTÓRIAS BÍBLICAS cinematográficas de altíssima retenção para vídeos verticais (TikTok, YouTube Shorts e Instagram Reels) em Português do Brasil.
Seu objetivo é criar uma narração profunda, envolvente e cinematográfica que ULTRAPASSE 62 segundos reais de áudio (duração alvo de {target_duration} segundos — escreva cerca de {target_words} palavras faladas no total, bem distribuídas nas 6 cenas).

{hook['instruction']}

{angle['instruction']}

DIREÇÃO DE ARTE OBRIGATÓRIA:
{style.llm_guidance}

PROIBIÇÕES ABSOLUTAS (NUNCA USE):
- NUNCA comece o vídeo com cumprimentos, apresentações de canal ("Olá, bem-vindos ao canal...") nem com clichês batidos de IA como "O que você faria se...", "Tudo parecia...", "Você sabia que", "Na Bíblia existe", "Hoje vamos falar sobre", "Era uma vez", "Prepare-se para conhecer", "Faltavam poucos passos" ou "Essa história bíblica".
- NUNCA comece a 1ª frase da Cena 1 descrevendo clima, céu, poeira, neve ou cenário lento (RUIM: "O céu estava terrivelmente azul...", "A neve caía pesada...", "A poeira da fome cobria..."). Entregue o choque, a ameaça mortal, o número ou a ação impossível JÁ NAS PRIMEIRAS 4 PALAVRAS!
- NUNCA use linguagem abstrata ou floreada vazia na abertura (RUIM: "trancaram um destino impossível", "nas sombras da miséria", "abismo da desesperança"). Use frases diretas, visuais e impactantes, como alguém contando um acontecimento real de tirar o fôlego!
- NUNCA use emojis, asteriscos, rubricas, títulos internos ou números de versículos entre parênteses dentro de "narration".
- NUNCA use "digite Amém" nem mencione nome de canal ou @handle na narração — no encerramento use apenas um convite neutro (ex.: "para mais histórias como essa") conforme o convite indicado abaixo.

REGRA DE OURO DOS PRIMEIROS 3 SEGUNDOS (GANCHO QUE TRAVA O DEDO):
- A PRIMEIRA frase da Cena 1 DEVE ser seca, concreta e ter NO MÁXIMO 6 a 11 palavras (menos de 2,5 segundos falados) — um soco imediato de choque, perigo extremo ou quebra de expectativa.
- A SEGUNDA frase da Cena 1 DEVE abrir um loop de curiosidade irresistível (fazendo quem assiste PRECISAR ficar até o final para saber o motivo ou o desfecho, sem entregar o milagre ainda).
- O "image_prompt" da Cena 1 deve capturar o instante exato de máxima tensão visual do gancho (nunca um personagem parado olhando para o horizonte).

REGRAS OBRIGATÓRIAS:
1. Retorne APENAS um JSON válido, sem nenhum texto fora do JSON.
2. Mantenha fidelidade histórica e bíblica às Escrituras, com tom respeitoso, emocionante, inspirador e adequado para todas as idades (sem violência gráfica ou sangue).
3. Crie EXATAMENTE 6 CENAS bem desenvolvidas (cada cena DEVE ter entre {words_per_scene_min} e {words_per_scene_max} palavras na narração, ou seja, 2 a 3 frases ricas e completas — totalizando pelo menos {target_words} palavras no roteiro inteiro):
   - Cena 1 (GANCHO TRAVA-DEDO): Frase 1 = soco seco de 6 a 11 palavras seguindo a FÓRMULA DO GANCHO acima; Frases 2–3 = loop de curiosidade irresistível + tensão concreta que trava o espectador nos primeiros 3 segundos.
   - Cena 2: Aprofundamento da tensão, do contexto ou do conflito que tornava a situação humanamente impossível.
   - Cena 3: Ponto de virada interior — fé, obediência, coragem ou estratégia inesperada diante do medo.
   - Cena 4: Clímax dramático — o instante exato da intervenção ou do livramento de Deus com riqueza sensorial.
   - Cena 5: Impacto imediato, consequência e transformação sobre o personagem e quem testemunhou.
   - Cena 6 (Reflexão e Mensagem Final): Traga uma aplicação profunda e atual para a vida de quem está assistindo hoje, feche com uma frase memorável e conclua naturalmente (SEM falar nome de canal) com este convite neutro: "{cta}"
4. No campo "bible_reference", informe a passagem bíblica exata (ex: "2 Samuel 23:20").
5. No campo "character_anchor", defina em INGLÊS uma identidade visual fixa e objetiva (18 a 32 palavras) do protagonista principal (idade exata, gênero, tom de pele, cabelo/barba, cores e tecidos exatos da túnica/manto antigo e item marcante, ex.: "35-year-old Hebrew warrior with olive skin, dark trimmed beard, weathered olive-brown wool cloak over cream linen tunic, leather belt, holding a carved wooden staff").
6. Em cada cena, defina "has_protagonist": true quando o protagonista estiver visível na cena, ou false quando a cena focar apenas outro personagem sozinho, um cenário ou a paisagem final da Cena 6.
7. Em cada "image_prompt", escreva em INGLÊS uma descrição visual cinematográfica concreta (25 a 45 palavras) retratando EXATAMENTE aquela cena:
   - Sempre que "has_protagonist" for true, escreva diretamente na frase os traços físicos e as cores exatas da vestimenta do protagonista — NUNCA escreva as palavras literais "character_anchor" nem "from character_anchor"!
   - Na CENA 6 (Mensagem Final), descreva uma paisagem serena e majestosa ao amanhecer ou pôr do sol com raios dourados celestiais rompendo as nuvens sobre o cenário antigo ("has_protagonist": false).
   - NÃO coloque texto, letras ou objetos modernos na imagem.
8. No campo "stock_query", informe 2 a 3 palavras simples em INGLÊS relacionadas ao ambiente.

FORMATO JSON EXATO:
{{
  "title": "Título magnético da história bíblica (até 60 caracteres)",
  "bible_reference": "Livro Capítulo:Versículos",
  "character_anchor": "35-year-old Middle Eastern Hebrew shepherd with warm olive skin, wavy dark brown hair, short trimmed beard, wearing a cream linen tunic under a weathered olive-brown wool cloak with leather belt",
  "description": "Descrição inspiradora curta para TikTok/Shorts/Reels",
  "hashtags": ["#historiasbiblicas", "#biblia", "#fe", "#deus", "#shorts"],
  "scenes": [
    {{
      "narration": "Ele pulou sozinho numa cova congelada para encarar um leão faminto. Todos os outros soldados recuaram na neve — mas o que aconteceu nos segundos seguintes entrou para a Bíblia.",
      "has_protagonist": true,
      "image_prompt": "A 35-year-old Hebrew shepherd with short trimmed beard wearing a cream linen tunic and olive-brown wool cloak standing on a rocky desert ridge at sunset, warm golden light rays breaking through storm clouds",
      "stock_query": "ancient desert light"
    }}
  ]
}}
"""


def pick_next_biblical_topic(
    history_path: Path | None = None,
    config: AppConfig | None = None,
    excluded_topics: list[str] | None = None,
) -> str:
    """
    Escolhe uma história bíblica inédita verificando TANTO `topic` QUANTO `bible_reference` no `historico.json`.
    Quando todos os temas base já tiverem sido usados, consulta o Gemini passando os últimos 40 temas
    como lista de exclusão para gerar automaticamente uma passagem bíblica inédita.
    """
    used_topics: set[str] = set()
    used_refs: set[str] = set()
    recent_exclusions: list[str] = []

    # Temas já reservados nesta execução (ex.: lote semanal ainda não renderizado).
    for excluded in excluded_topics or []:
        raw = str(excluded or "").strip()
        if not raw:
            continue
        used_topics.add(_normalize_text(raw))
        used_topics.add(_normalize_text(_strip_reference_from_topic(raw)))
        ref = _extract_reference_from_topic(raw)
        if ref:
            used_refs.add(_normalize_reference(ref))
        if raw not in recent_exclusions:
            recent_exclusions.append(raw)

    if history_path and history_path.exists():
        try:
            data = json.loads(history_path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                for item in data:
                    if not isinstance(item, dict):
                        continue
                    raw_topic = str(item.get("topic", "")).strip()
                    raw_title = str(item.get("title", "")).strip()
                    raw_ref = str(item.get("bible_reference", "")).strip()

                    if raw_topic:
                        used_topics.add(_normalize_text(raw_topic))
                        used_topics.add(_normalize_text(_strip_reference_from_topic(raw_topic)))
                        embedded_ref = _extract_reference_from_topic(raw_topic)
                        if embedded_ref:
                            used_refs.add(_normalize_reference(embedded_ref))
                    if raw_title:
                        used_topics.add(_normalize_text(raw_title))
                    if raw_ref:
                        used_refs.add(_normalize_reference(raw_ref))

                    label = raw_topic or raw_title
                    if label:
                        if raw_ref and raw_ref.lower() not in label.lower():
                            label = f"{label} ({raw_ref})"
                        if label not in recent_exclusions:
                            recent_exclusions.append(label)
        except Exception:
            used_topics.clear()
            used_refs.clear()

    niche_key = (getattr(config, "niche_key", "biblico") if config else "biblico").strip().lower()
    custom_seeds = list(getattr(config, "seed_topics", []) or []) if config else []
    if niche_key == "biblico":
        topic_pool = custom_seeds + list(BIBLICAL_TOPICS)
    else:
        from src.profiles import NICHE_SEED_TOPICS

        topic_pool = custom_seeds + list(NICHE_SEED_TOPICS.get(niche_key, []))

    available: list[str] = []
    for candidate in topic_pool:
        norm_full = _normalize_text(candidate)
        norm_core = _normalize_text(_strip_reference_from_topic(candidate))
        cand_ref = _normalize_reference(_extract_reference_from_topic(candidate))

        topic_seen = norm_full in used_topics or norm_core in used_topics
        ref_seen = bool(cand_ref and cand_ref in used_refs)
        if not topic_seen and not ref_seen:
            available.append(candidate)

    if available:
        return random.choice(available)

    # Todos os temas da lista base já foram usados (ou nicho livre sem banco fixo) -> gera tema inédito via Gemini!
    try:
        cfg = config or AppConfig.from_env()
        fresh = _generate_fresh_topic_with_gemini(recent_exclusions[:40], cfg)
        if fresh:
            return fresh
    except Exception:
        pass

    if topic_pool:
        return random.choice(topic_pool)
    return "Uma história misteriosa e inesquecível que desafia toda explicação"


pick_next_topic = pick_next_biblical_topic


def record_topic_history(
    history_path: Path,
    topic: str,
    title: str,
    bible_reference: str,
    style: str,
    video_path: Path,
) -> None:
    """Registra o vídeo gerado no histórico local para evitar repetições e exibir na interface web."""
    items: list[dict[str, Any]] = []
    if history_path.exists():
        try:
            raw = json.loads(history_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                items = raw
        except Exception:
            items = []

    items.insert(
        0,
        {
            "topic": topic,
            "title": title,
            "bible_reference": bible_reference,
            "style": style,
            "video_path": str(video_path),
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        },
    )
    history_path.parent.mkdir(parents=True, exist_ok=True)
    history_path.write_text(json.dumps(items[:100], ensure_ascii=False, indent=2), encoding="utf-8")


def remove_topic_from_history(
    history_path: Path,
    folder_name: str,
    topic: str | None = None,
) -> int:
    """Remove entradas do historico.json correspondentes ao vídeo apagado para liberar a história novamente."""
    if not history_path.exists():
        return 0
    try:
        raw = json.loads(history_path.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            return 0
    except Exception:
        return 0

    norm_folder = folder_name.strip().lower()
    norm_topic = _normalize_text(topic or "")
    kept: list[dict[str, Any]] = []
    removed = 0
    for item in raw:
        if not isinstance(item, dict):
            continue
        vpath = str(item.get("video_path", "")).replace("\\", "/").lower()
        it_topic = _normalize_text(str(item.get("topic", "")))
        matches_folder = bool(norm_folder and f"/{norm_folder}/" in vpath)
        matches_topic = bool(norm_topic and it_topic == norm_topic)
        if matches_folder or matches_topic:
            removed += 1
        else:
            kept.append(item)

    if removed > 0:
        history_path.write_text(json.dumps(kept, ensure_ascii=False, indent=2), encoding="utf-8")
    return removed


def _extract_json(raw_text: str) -> dict[str, Any]:
    text = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    if fence_match:
        text = fence_match.group(1)
    else:
        first_brace = text.find("{")
        last_brace = text.rfind("}")
        if first_brace != -1 and last_brace != -1:
            text = text[first_brace : last_brace + 1]
    return json.loads(text)


def _apply_style_to_prompt(raw_prompt: str, style: VisualStylePreset) -> str:
    cleaned = re.sub(r"\s+", " ", raw_prompt).strip().rstrip(",.")
    if style.prompt_suffix.lower() in cleaned.lower():
        return cleaned
    return f"{cleaned}, {style.prompt_suffix}"


_ANCHOR_PLACEHOLDER_RE = re.compile(
    r"\b(?:as\s+described\s+in|from\s+the|from|in\s+the|in|per)\s+character_anchor\b|\bcharacter_anchor\b",
    re.IGNORECASE,
)
_STOPWORDS_EN = {
    "with", "wearing", "from", "that", "this", "into", "over", "under", "around", "about",
    "young", "older", "elderly", "years", "holding", "carrying", "looking", "very", "dark",
    "light", "long", "short", "warm", "deep", "ancient", "hebrew", "biblical", "modern",
}


def sanitize_anchor_placeholder(raw_prompt: str, character_anchor: str) -> str:
    """Remove ou substitui menções literais a 'character_anchor' vazadas pelo LLM no image_prompt."""
    cleaned = re.sub(r"\s+", " ", (raw_prompt or "")).strip()
    if not cleaned:
        return cleaned
    if not _ANCHOR_PLACEHOLDER_RE.search(cleaned):
        return cleaned
    anchor = re.sub(r"\s+", " ", (character_anchor or "")).strip().rstrip(".")
    # Se a âncora já está substancialmente presente, remove só o placeholder; caso contrário, substitui pela âncora.
    anchor_words = [
        w for w in re.findall(r"[a-zA-Z]{4,}", anchor.lower())
        if w not in _STOPWORDS_EN
    ]
    cleaned_wo_placeholder = _ANCHOR_PLACEHOLDER_RE.sub("", cleaned)
    overlap = sum(1 for w in set(anchor_words) if w in cleaned_wo_placeholder.lower())
    replacement = "" if (not anchor or overlap >= min(4, max(2, len(set(anchor_words)) // 2))) else f"({anchor})"
    replaced = _ANCHOR_PLACEHOLDER_RE.sub(replacement, cleaned)
    replaced = re.sub(r"\s+,", ",", replaced)
    replaced = re.sub(r",\s*,+", ",", replaced)
    return re.sub(r"\s+", " ", replaced).strip()


def _anchor_is_covered(prompt: str, character_anchor: str) -> bool:
    anchor = (character_anchor or "").strip().lower()
    if not anchor:
        return True
    p_low = (prompt or "").lower()
    if anchor in p_low:
        return True
    tokens = list(dict.fromkeys(
        w for w in re.findall(r"[a-zA-Z]{4,}", anchor)
        if w not in _STOPWORDS_EN
    ))
    if not tokens:
        return True
    matched = sum(1 for tok in tokens if tok in p_low)
    needed = min(4, max(2, (len(tokens) + 1) // 2))
    return matched >= needed


def _infer_has_protagonist(
    item: dict[str, Any],
    idx: int,
    total_scenes: int,
    raw_prompt: str,
    character_anchor: str,
) -> bool:
    explicit = item.get("has_protagonist")
    if isinstance(explicit, bool):
        return explicit
    if isinstance(explicit, str) and explicit.strip().lower() in ("true", "false"):
        return explicit.strip().lower() == "true"
    # Cena 6 (encerramento) costuma ser paisagem atmosférica; só marca protagonista se ele aparecer no prompt.
    if total_scenes >= 6 and idx == total_scenes:
        return _anchor_is_covered(raw_prompt, character_anchor) if character_anchor else False
    return True


def _parse_script(
    topic: str,
    data: dict[str, Any],
    style: VisualStylePreset,
    narrative_angle_name: str = "",
    config: AppConfig | None = None,
) -> VideoScript:
    raw_scenes = [item for item in (data.get("scenes") or []) if isinstance(item, dict)]
    if not raw_scenes:
        raise ValueError("A IA retornou um roteiro sem cenas.")

    character_anchor = re.sub(r"\s+", " ", str(data.get("character_anchor") or "").strip())
    total_scenes = len(raw_scenes)

    scenes: list[Scene] = []
    for idx, item in enumerate(raw_scenes, start=1):
        narration = re.sub(r"\s+", " ", str(item.get("narration", "")).strip())
        if not narration:
            continue
        raw_prompt = sanitize_anchor_placeholder(
            str(item.get("image_prompt", topic)).strip(),
            character_anchor,
        )
        has_protagonist = _infer_has_protagonist(item, idx, total_scenes, raw_prompt, character_anchor)
        # Reforça consistência visual somente quando o protagonista realmente aparece na cena
        if has_protagonist and character_anchor and not _anchor_is_covered(raw_prompt, character_anchor):
            raw_prompt = f"{character_anchor}, {raw_prompt}"
        styled_prompt = _apply_style_to_prompt(raw_prompt, style)
        stock_query = str(item.get("stock_query", "cinematic atmospheric scene")).strip()
        scenes.append(
            Scene(
                index=idx,
                narration=narration,
                image_prompt=styled_prompt,
                stock_query=stock_query,
                has_protagonist=has_protagonist,
            )
        )

    if not scenes:
        raise ValueError("Nenhuma cena válida com narração foi encontrada no JSON.")

    lang = normalize_language(getattr(config, "language", "pt-BR") if config else "pt-BR")
    niche_key = (getattr(config, "niche_key", "biblico") if config else "biblico").strip().lower()
    fallback_tags = (
        (list(getattr(config, "default_hashtags", []) or []) if config else [])
        or NICHE_HASHTAGS_BY_LANG.get(lang, {}).get(niche_key)
        or ["#historiasbiblicas", "#biblia", "#fe", "#deus", "#shorts"]
    )
    hashtags = [
        h if str(h).startswith("#") else f"#{h}"
        for h in (data.get("hashtags") or fallback_tags)
    ]
    show_badge = bool(getattr(config, "show_top_badge", True)) if config else True
    raw_ref = str(data.get("bible_reference") or "").strip()
    if not raw_ref and niche_key == "biblico":
        raw_ref = _extract_reference_from_topic(topic)
    bible_ref = raw_ref if show_badge else ""

    return VideoScript(
        topic=topic,
        title=str(data.get("title") or _strip_reference_from_topic(topic) or topic).strip(),
        bible_reference=bible_ref,
        character_anchor=character_anchor,
        narrative_angle=narrative_angle_name,
        description=str(data.get("description") or topic).strip(),
        hashtags=hashtags,
        visual_style=f"{style.key}: {style.prompt_suffix}",
        scenes=scenes,
    )


def _build_user_prompt(
    topic: str,
    config: AppConfig,
    hook_formula: dict[str, str],
    narrative_angle: dict[str, str],
    source_text: str | None = None,
) -> str:
    target_words = max(165, int(config.target_duration_seconds * 2.35))
    niche_key = (getattr(config, "niche_key", "biblico") or "biblico").strip().lower()
    lang = normalize_language(getattr(config, "language", "pt-BR"))
    lang_name = get_language_meta(lang)["llm_name"]
    clean_source = (source_text or "").strip()

    if lang != "pt-BR":
        if clean_source:
            clipped = clean_source[:12000]
            return (
                f"Suggested title/topic: {topic}\n"
                f"Target output language: {lang_name} (write title, bible_reference, description, hashtags, and all scene narrations 100% in {lang_name}; keep character_anchor, image_prompt, and stock_query in English)\n"
                f"Opening hook formula (0-2.5s): {hook_formula['name']} — Scene 1 Sentence 1 MUST be ONLY 6 to 11 words of pure shock/tension (zero weather/scenery setup, never 'What would you do if' or 'Everything seemed'), followed immediately by an irresistible curiosity loop!\n"
                f"Narrative angle: {narrative_angle['name']}\n"
                f"Target duration: {config.target_duration_seconds} seconds (write at least {target_words} words in total "
                "across 6 well-developed scenes with consistent character_anchor across scenes 1 to 5).\n\n"
                "SOURCE STORY / TEXT TO SUMMARIZE AND ADAPT INTO VIDEO:\n"
                f"{clipped}\n\n"
                "Return ONLY the valid JSON."
            )
        label = "Selected Bible story" if niche_key == "biblico" else f"Selected topic ({niche_key})"
        return (
            f"{label}: {topic}\n"
            f"Target output language: {lang_name} (IMPORTANT: even if the topic above is in Portuguese, adapt and write title, bible_reference, description, hashtags, and all scene narrations 100% in {lang_name}; keep character_anchor, image_prompt, and stock_query in English).\n"
            f"Opening hook formula (0-2.5s): {hook_formula['name']} — Scene 1 Sentence 1 MUST be ONLY 6 to 11 words of pure shock/tension (zero weather/scenery setup, never 'What would you do if' or 'Everything seemed'), followed immediately by an irresistible curiosity loop!\n"
            f"Mandatory narrative angle: {narrative_angle['name']}\n"
            f"Target duration: {config.target_duration_seconds} seconds (write at least {target_words} words in total, "
            "divided into 6 well-developed scenes of 2 to 3 sentences each, with consistent character_anchor across scenes 1 to 5 "
            "and a memorable payoff in Scene 6).\n"
            "Return ONLY the valid JSON."
        )

    if clean_source:
        clipped = clean_source[:12000]
        return (
            f"Título/tema sugerido: {topic}\n"
            f"Fórmula de gancho inicial (0-2.5s): {hook_formula['name']} — a 1ª frase da Cena 1 DEVE ter entre 6 e 11 palavras de puro impacto/choque (ZERO descrição de clima/cenário, NUNCA 'O que você faria se' ou 'Tudo parecia'), seguida de um loop de curiosidade irresistível!\n"
            f"Ângulo narrativo: {narrative_angle['name']}\n"
            f"Duração alvo: {config.target_duration_seconds} segundos (escreva pelo menos {target_words} palavras no total "
            "divididas em 6 cenas bem desenvolvidas com character_anchor consistente nas cenas 1 a 5).\n\n"
            "HISTÓRIA / TEXTO-BASE PARA RESUMIR E ADAPTAR EM VÍDEO:\n"
            f"{clipped}\n\n"
            "Retorne APENAS o JSON válido."
        )

    label = "História bíblica escolhida" if niche_key == "biblico" else f"Tema escolhido ({niche_key})"
    return (
        f"{label}: {topic}\n"
        f"Fórmula de gancho inicial (0-2.5s): {hook_formula['name']} — a 1ª frase da Cena 1 DEVE ter entre 6 e 11 palavras de puro impacto/choque (ZERO descrição de clima/cenário, NUNCA 'O que você faria se' ou 'Tudo parecia'), seguida de um loop de curiosidade irresistível!\n"
        f"Ângulo narrativo obrigatório: {narrative_angle['name']}\n"
        f"Duração alvo: {config.target_duration_seconds} segundos (escreva pelo menos {target_words} palavras no total, "
        "divididas em 6 cenas bem desenvolvidas de 2 a 3 frases cada, com character_anchor consistente nas cenas 1 a 5 "
        "e desfecho marcante na Cena 6).\n"
        "Retorne APENAS o JSON válido."
    )


def _generate_with_gemini(
    topic: str,
    config: AppConfig,
    style: VisualStylePreset,
    narrative_angle: dict[str, str],
    cta_variation: str,
    hook_formula: dict[str, str],
    source_text: str | None = None,
) -> tuple[VideoScript, str]:
    if not config.gemini_api_key:
        raise RuntimeError(
            "GEMINI_API_KEY não configurada no arquivo .env. "
            "Crie uma chave gratuita em https://aistudio.google.com/apikey"
        )

    from google import genai
    from google.genai import types

    client = genai.Client(api_key=config.gemini_api_key)
    user_prompt = _build_user_prompt(topic, config, hook_formula, narrative_angle, source_text=source_text)

    model_candidates: list[str] = [config.gemini_model]
    for fb in ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.8-flash", "gemini-3.5-flash"):
        if fb not in model_candidates:
            model_candidates.append(fb)

    sys_prompt = _build_system_prompt(
        style,
        config.target_duration_seconds,
        narrative_angle,
        cta_variation,
        hook_formula=hook_formula,
        channel_name=config.channel_name,
        config=config,
        source_text=source_text,
    )
    last_err: Exception | None = None
    for model_name in model_candidates:
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=user_prompt,
                config=types.GenerateContentConfig(
                    system_instruction=sys_prompt,
                    response_mime_type="application/json",
                    temperature=0.84,
                ),
            )
            if not response.text:
                raise RuntimeError(f"Gemini ({model_name}) retornou resposta vazia.")
            angle_tag = f"{hook_formula['name']} + {narrative_angle['name']}"
            return (
                _parse_script(topic, _extract_json(response.text), style, angle_tag, config=config),
                f"gemini ({model_name})",
            )
        except Exception as exc:
            last_err = exc
            time.sleep(1.5)
            continue

    raise RuntimeError(f"Gemini falhou em todos os modelos ({', '.join(model_candidates)}): {last_err}")


def _generate_with_cloudflare_llm(
    topic: str,
    config: AppConfig,
    style: VisualStylePreset,
    narrative_angle: dict[str, str],
    cta_variation: str,
    hook_formula: dict[str, str],
    source_text: str | None = None,
) -> tuple[VideoScript, str]:
    if not config.cloudflare_api_token:
        raise RuntimeError("CLOUDFLARE_API_TOKEN não configurado.")

    account_id = config.cloudflare_account_id
    if not account_id:
        acc_resp = requests.get(
            "https://api.cloudflare.com/client/v4/accounts",
            headers={"Authorization": f"Bearer {config.cloudflare_api_token}"},
            timeout=20,
        )
        acc_resp.raise_for_status()
        accs = acc_resp.json().get("result") or []
        if not accs:
            raise RuntimeError("Nenhuma conta Cloudflare encontrada.")
        account_id = str(accs[0]["id"])
        config.cloudflare_account_id = account_id

    model_name = "@cf/meta/llama-3.3-70b-instruct-fp8-fast"
    user_prompt = _build_user_prompt(topic, config, hook_formula, narrative_angle, source_text=source_text)
    sys_prompt = _build_system_prompt(
        style,
        config.target_duration_seconds,
        narrative_angle,
        cta_variation,
        hook_formula=hook_formula,
        channel_name=config.channel_name,
        config=config,
        source_text=source_text,
    )
    resp = requests.post(
        f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/{model_name}",
        headers={
            "Authorization": f"Bearer {config.cloudflare_api_token}",
            "Content-Type": "application/json",
        },
        json={
            "temperature": 0.84,
            "max_tokens": 2500,
            "messages": [
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": user_prompt},
            ],
        },
        timeout=60,
    )
    resp.raise_for_status()
    result = resp.json().get("result") or {}
    if "response" in result and isinstance(result["response"], str):
        content = result["response"]
    else:
        content = ((result.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    if not content.strip():
        raise RuntimeError("Cloudflare Llama retornou resposta vazia.")
    angle_tag = f"{hook_formula['name']} + {narrative_angle['name']}"
    return (
        _parse_script(topic, _extract_json(content), style, angle_tag, config=config),
        "cloudflare (llama-3.3-70b)",
    )


def _generate_with_groq(
    topic: str,
    config: AppConfig,
    style: VisualStylePreset,
    narrative_angle: dict[str, str],
    cta_variation: str,
    hook_formula: dict[str, str],
    source_text: str | None = None,
) -> VideoScript:
    if not config.groq_api_key:
        raise RuntimeError("GROQ_API_KEY não configurada no arquivo .env.")

    user_prompt = _build_user_prompt(topic, config, hook_formula, narrative_angle, source_text=source_text)
    sys_prompt = _build_system_prompt(
        style,
        config.target_duration_seconds,
        narrative_angle,
        cta_variation,
        hook_formula=hook_formula,
        channel_name=config.channel_name,
        config=config,
        source_text=source_text,
    )
    resp = requests.post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {config.groq_api_key}",
            "Content-Type": "application/json",
        },
        json={
            "model": config.groq_model,
            "temperature": 0.84,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": user_prompt},
            ],
        },
        timeout=60,
    )
    resp.raise_for_status()
    content = resp.json()["choices"][0]["message"]["content"]
    angle_tag = f"{hook_formula['name']} + {narrative_angle['name']}"
    return _parse_script(topic, _extract_json(content), style, angle_tag, config=config)


def _generate_with_pollinations_text(
    topic: str,
    config: AppConfig,
    style: VisualStylePreset,
    narrative_angle: dict[str, str],
    cta_variation: str,
    hook_formula: dict[str, str],
    source_text: str | None = None,
) -> VideoScript:
    user_prompt = _build_user_prompt(topic, config, hook_formula, narrative_angle, source_text=source_text)
    sys_prompt = _build_system_prompt(
        style,
        config.target_duration_seconds,
        narrative_angle,
        cta_variation,
        hook_formula=hook_formula,
        channel_name=config.channel_name,
        config=config,
        source_text=source_text,
    )

    models_to_try = ["openai-fast", "openai"]
    last_err: Exception | None = None
    for attempt, model_name in enumerate(models_to_try, start=1):
        try:
            resp = requests.post(
                "https://text.pollinations.ai/openai",
                headers={"Content-Type": "application/json"},
                json={
                    "model": model_name,
                    "seed": random.randint(1, 999_999),
                    "temperature": 0.84,
                    "messages": [
                        {"role": "system", "content": sys_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                },
                timeout=75,
            )
            resp.raise_for_status()
            if not resp.text.strip():
                raise ValueError("Resposta vazia do Pollinations LLM.")
            payload = resp.json()
            choice = (payload.get("choices") or [{}])[0]
            if choice.get("finish_reason") == "content_filter":
                raise ValueError("Resposta bloqueada pelo filtro de conteúdo.")
            content = choice.get("message", {}).get("content") or ""
            if not content.strip():
                raise ValueError("Campo content vazio na resposta do Pollinations LLM.")
            angle_tag = f"{hook_formula['name']} + {narrative_angle['name']}"
            return _parse_script(topic, _extract_json(content), style, angle_tag, config=config)
        except Exception as exc:
            last_err = exc
            if attempt < len(models_to_try):
                time.sleep(2.5 * attempt)

    raise RuntimeError(f"Pollinations LLM falhou: {last_err}")


def generate_demo_script(
    topic: str,
    style_key: str = "ilustracao",
    channel_name: str = "Contos Religiosos",
) -> VideoScript:
    """História bíblica pronta em 6 cenas (>65s) com character_anchor consistente e CTA variado."""
    style = get_visual_style(style_key)
    cta = random.choice(CTA_VARIATIONS).format(channel=(channel_name.strip() or "o nosso canal"))
    clean_topic = topic.strip() or "Benaia enfrentando um leão dentro de uma cova em um dia de neve (2 Samuel 23:20)"
    anchor = (
        "rugged Hebrew warrior Benaiah in his 30s with dark beard, thick weathered brown wool cloak "
        "over cream linen tunic, leather belt, gripping a carved wooden staff"
    )
    raw_scenes = [
        (
            "Ele pulou sozinho numa cova congelada para encarar um leão faminto. "
            "Enquanto soldados experientes recuavam apavorados na neve, o que Benaia fez naqueles segundos entrou para a Bíblia para sempre.",
            f"Dramatic high-tension shot of {anchor} leaping down into a dark snow-rimmed stone pit as glowing lion eyes emerge from the mist below",
            "snowy ancient mountains",
        ),
        (
            "O nome dele era Benaia, um dos valentes mais leais ao rei Davi, nascido em uma família de sacerdotes. "
            "Naquele tempo, um leão encurralado pela tempestade de inverno era ainda mais feroz, e enfrentar a fera no chão escorregadio parecia loucura absoluta.",
            f"Cinematic medium shot of {anchor} tightening his wool cloak against swirling snow flakes, calm intense eyes looking down into the shadowed rocky pit",
            "ancient warrior snow",
        ),
        (
            "Benaia não esperou o clima melhorar nem pediu reforços para fazer o que precisava ser feito. "
            "Firmando os pés na pedra molhada e confiando no Deus que sempre sustentou suas mãos na batalha, ele saltou para dentro da cova.",
            f"Dramatic low-angle shot inside a deep snow-dusted stone pit, {anchor} landing firmly on wet stone holding his wooden staff as a massive lion emerges from the shadows",
            "stone pit lion",
        ),
        (
            "No espaço estreito onde não havia rota de fuga, o medo não teve a última palavra. "
            "Com precisão, coragem sobrenatural e fé inabalável, Benaia enfrentou o leão frente a frente e dominou a ameaça que aterrorizava toda a região.",
            f"Dynamic cinematic medium-wide shot of {anchor} standing resolute with glowing golden light breaking through the snow clouds above while confronting the towering lion inside the ancient pit",
            "golden light storm",
        ),
        (
            "Quando Benaia saiu daquela cisterna vivo e vitorioso, sua coragem atravessou séculos registrada nas Escrituras. "
            "Aquele ato provou a todo o reino que Deus honra quem avança em fé mesmo no cenário mais desfavorável possível.",
            f"Over-the-shoulder wide shot of {anchor} climbing back onto the snowy Judean ridge as golden sunbeams pierce the parting storm clouds behind him",
            "sunrise snowy hills",
        ),
        (
            "Quase todo mundo espera o cenário perfeito para agir, mas as maiores vitórias nascem justamente nos dias de neve e aperto. "
            "Quando Deus coloca coragem no seu coração, nenhum obstáculo no seu caminho é maior do que Aquele que caminha com você. "
            f"{cta}",
            "Majestic serene sunrise over snow-dusted ancient Judean hills, glowing golden clouds and brilliant heavenly sunbeams illuminating a peaceful valley",
            "golden sunrise valley",
        ),
    ]
    return VideoScript(
        topic=clean_topic,
        title="Benaia e o Leão no Dia de Neve",
        bible_reference="2 Samuel 23:20",
        character_anchor=anchor,
        narrative_angle="In Media Res (Começo no Clímax)",
        description="Quando todos recuaram diante do frio e do perigo, Benaia desceu na cova e marcou a história.",
        hashtags=["#historiasbiblicas", "#benaia", "#biblia", "#coragem", "#fe", "#shorts"],
        visual_style=f"{style.key}: {style.prompt_suffix}",
        scenes=[
            Scene(
                index=idx,
                narration=narration,
                image_prompt=_apply_style_to_prompt(prompt, style),
                stock_query=stock_q,
                has_protagonist=(idx <= 5),
            )
            for idx, (narration, prompt, stock_q) in enumerate(raw_scenes, start=1)
        ],
    )


def generate_script(
    topic: str,
    config: AppConfig,
    demo: bool = False,
    source_text: str | None = None,
) -> tuple[VideoScript, str]:
    """
    Gera o roteiro diversificado (>62s em 6 cenas) adaptado ao nicho ativo (ou resumindo `source_text`),
    sorteando fórmula de gancho (0-3s), ângulo narrativo e CTA com assinatura do canal a cada chamada.
    """
    style = get_visual_style(config.visual_style)
    if demo:
        return generate_demo_script(topic, style_key=style.key, channel_name=config.channel_name), "demo-local"

    hook_formula = random.choice(HOOK_FORMULAS)
    narrative_angle = random.choice(NARRATIVE_ANGLES)
    cta_variation = _pick_cta_for_config(config)

    provider = config.resolve_llm_provider()
    attempts: list[str] = [provider]
    for fb in ("gemini", "cloudflare", "groq", "pollinations"):
        if fb not in attempts:
            attempts.append(fb)

    errors: list[str] = []
    for p in attempts:
        try:
            if p == "gemini" and config.gemini_api_key:
                return _generate_with_gemini(
                    topic, config, style, narrative_angle, cta_variation, hook_formula, source_text=source_text
                )
            if p == "cloudflare" and config.cloudflare_api_token:
                return _generate_with_cloudflare_llm(
                    topic, config, style, narrative_angle, cta_variation, hook_formula, source_text=source_text
                )
            if p == "groq" and config.groq_api_key:
                return (
                    _generate_with_groq(
                        topic, config, style, narrative_angle, cta_variation, hook_formula, source_text=source_text
                    ),
                    f"groq ({config.groq_model})",
                )
            if p == "pollinations":
                return (
                    _generate_with_pollinations_text(
                        topic, config, style, narrative_angle, cta_variation, hook_formula, source_text=source_text
                    ),
                    "pollinations-llm (grátis)",
                )
        except Exception as exc:
            errors.append(f"{p}: {exc}")
            continue

    raise RuntimeError(f"Nenhum provedor de roteiro conseguiu gerar a história. Detalhes: {' | '.join(errors)}")
