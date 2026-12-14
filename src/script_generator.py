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
    },
    {
        "name": "Contexto Histórico Oculto",
        "instruction": (
            "ABORDAGEM NARRATIVA — CONTEXTO HISTÓRICO OCULTO: Enriqueça a história com detalhes culturais, geográficos "
            "ou históricos reais do Oriente Médio antigo (costumes da época, peso real das leis, distância, clima ou simbolismo) "
            "que revelam um significado profundo que quase ninguém percebe numa leitura superficial."
        ),
    },
    {
        "name": "Vulnerabilidade e Humanidade",
        "instruction": (
            "ABORDAGEM NARRATIVA — VULNERABILIDADE E HUMANIDADE: Mostre o lado profundamente humano do personagem bíblico "
            "— seu medo real, cansaço, dúvida, solidão ou sentimento de incapacidade — antes de revelar como a graça "
            "e o poder de Deus atuaram justamente na sua fraqueza."
        ),
    },
    {
        "name": "Paradoxo e Estratégia Improvável",
        "instruction": (
            "ABORDAGEM NARRATIVA — PARADOXO E ESTRATÉGIA IMPROVÁVEL: Destaque o contraste chocante entre a lógica humana "
            "e o agir de Deus — mostrando por que o plano, a pessoa ou o recurso escolhido parecia absurdo aos olhos do mundo, "
            "mas foi exatamente o instrumento do milagre."
        ),
    },
    {
        "name": "Ponto de Vista de Quem Presenciou",
        "instruction": (
            "ABORDAGEM NARRATIVA — TESTEMUNHA OCULAR: Narre de forma altamente sensorial e imersiva, colocando o espectador "
            "como se estivesse ali no meio da cena observando tudo de perto — o silêncio tenso, os rostos ao redor, o som "
            "do vento ou da multidão e o espanto de quem presenciou o impossível acontecer."
        ),
    },
]


HOOK_FORMULAS: list[dict[str, str]] = [
    {
        "name": "Choque e Contraste",
        "instruction": (
            "FÓRMULA DO GANCHO (PRIMEIROS 3 SEGUNDOS) — CHOQUE E CONTRASTE: "
            "A primeiríssima frase da Cena 1 deve ter no máximo 16 palavras e abrir com uma imagem extrema ou contraste impossível "
            "que faz o espectador travar o dedo na tela na hora (ex.: 'Um único homem desceu em uma cova no meio da neve para encarar um leão faminto.')."
        ),
    },
    {
        "name": "Pergunta Provocativa",
        "instruction": (
            "FÓRMULA DO GANCHO (PRIMEIROS 3 SEGUNDOS) — PERGUNTA PROVOCATIVA: "
            "A primeiríssima frase da Cena 1 deve ter no máximo 16 palavras e jogar o espectador dentro de um dilema extremo "
            "(ex.: 'O que você faria se o homem mais poderoso do mundo proibisse você de orar sob pena de morte?')."
        ),
    },
    {
        "name": "Detalhe Oculto",
        "instruction": (
            "FÓRMULA DO GANCHO (PRIMEIROS 3 SEGUNDOS) — DETALHE OCULTO / QUEBRA DE PADRÃO: "
            "A primeiríssima frase da Cena 1 deve ter no máximo 17 palavras e desafiar o que quase todo mundo acha que sabe sobre a passagem "
            "(ex.: 'Quase todo mundo lembra da pedra de Davi, mas ignora o detalhe silencioso que realmente derrubou Golias.')."
        ),
    },
    {
        "name": "Urgência Imediata",
        "instruction": (
            "FÓRMULA DO GANCHO (PRIMEIROS 3 SEGUNDOS) — URGÊNCIA IMEDIATA: "
            "A primeiríssima frase da Cena 1 deve ter no máximo 16 palavras e criar sensação imediata de contagem regressiva ou perigo "
            "(ex.: 'Faltavam poucas horas para uma cidade inteira cair, quando Deus deu a ordem mais improvável da história.')."
        ),
    },
    {
        "name": "Emoção Direta",
        "instruction": (
            "FÓRMULA DO GANCHO (PRIMEIROS 3 SEGUNDOS) — EMOÇÃO DIRETA AO CORAÇÃO: "
            "A primeiríssima frase da Cena 1 deve ter no máximo 17 palavras e falar direto com quem está cansado ou esperando resposta "
            "(ex.: 'Se hoje você sente que Deus está em silêncio, escute o que aconteceu debaixo daquela árvore no deserto.')."
        ),
    },
    {
        "name": "Profecia e Mistério",
        "instruction": (
            "FÓRMULA DO GANCHO (PRIMEIROS 3 SEGUNDOS) — PROFECIA E MISTÉRIO: "
            "A primeiríssima frase da Cena 1 deve ter no máximo 17 palavras e abrir com uma promessa ou sinal sobrenatural aparentemente impossível "
            "(ex.: 'Tudo parecia perdido atrás de uma pedra selada havia quatro dias, até uma única voz ecoar lá fora.')."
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


def _generate_fresh_topic_with_gemini(
    excluded_entries: list[str],
    config: AppConfig,
) -> str | None:
    """Quando os temas base já foram usados (ou em nicho livre), pede ao Gemini um tema inédito para o nicho ativo."""
    if not config.gemini_api_key:
        return None

    from google import genai
    from google.genai import types

    client = genai.Client(api_key=config.gemini_api_key)
    exclusion_block = "\n".join(f"- {item}" for item in excluded_entries[:40]) or "- (nenhum ainda)"
    niche_key = (getattr(config, "niche_key", "biblico") or "biblico").strip().lower()
    niche_desc = (getattr(config, "niche_description", "") or "").strip()

    if niche_key == "biblico":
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
    channel_label = channel_name.strip() or "o nosso canal"

    custom_ctas = list(getattr(config, "cta_examples", []) or []) if config else []
    raw_cta = cta_variation or (random.choice(custom_ctas) if custom_ctas else random.choice(CTA_VARIATIONS))
    try:
        cta = raw_cta.format(channel="o canal")
    except Exception:
        cta = raw_cta

    target_words = max(165, int(target_duration * 2.35))
    words_per_scene_min = max(27, target_words // 6 - 3)
    words_per_scene_max = max(36, target_words // 6 + 6)
    has_source = bool((source_text or "").strip())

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
- NUNCA comece o vídeo com cumprimentos, apresentações de canal ("Olá, bem-vindos...") ou clichês batidos como "Você sabia que", "Hoje vamos falar sobre", "Era uma vez" ou "Prepare-se para conhecer". Comece direto no gancho explosivo nos primeiros 2 segundos!
- NUNCA fale o nome de nenhum canal nem @handle na narração — no encerramento use no máximo expressões neutras como "para mais histórias como essa".
- NUNCA use emojis, asteriscos, rubricas ou títulos internos dentro de "narration".
- NUNCA gere violência gráfica explícita, gore extremo ou conteúdo que viole políticas do YouTube/TikTok (mesmo no nicho de terror, foque em terror psicológico, suspense, atmosfera e reviravolta!).

REGRAS OBRIGATÓRIAS:
1. Retorne APENAS um JSON válido, sem nenhum texto fora do JSON.
2. Siga fielmente o nicho, o clima e o tom do canal descritos acima.
3. Crie EXATAMENTE 6 CENAS bem desenvolvidas (cada cena DEVE ter entre {words_per_scene_min} e {words_per_scene_max} palavras na narração, 2 a 3 frases completas — totalizando pelo menos {target_words} palavras):
   - Cena 1: Gancho explosivo imediato (máx. 16-17 palavras, seguindo a FÓRMULA DO GANCHO) + 1 frase que prende o espectador dentro da cena.
   - Cena 2: Construção do cenário, do mistério, do conflito ou da tensão crescente.
   - Cena 3: Complicação / ponto de virada — algo inesperado muda completamente a situação.
   - Cena 4: Clímax dramático — o momento de maior impacto emocional, tensão ou revelação com riqueza sensorial.
   - Cena 5: Consequência imediata / reviravolta ou descoberta marcante.
   - Cena 6 (Desfecho, Reflexão ou Virada Final + CTA): Feche com impacto memorável coerente com o nicho e conclua naturalmente com este convite: "{cta}"
{badge_rule}
5. No campo "character_anchor", defina em INGLÊS a aparência visual fixa do protagonista principal coerente com a época/nicho da história (idade aproximada, rosto, cabelo, roupas exatas, cores e objeto marcante).
6. Em cada "image_prompt", escreva em INGLÊS uma descrição visual cinematográfica (28 a 50 palavras) retratando EXATAMENTE aquela cena:
   - Comece sempre pelo plano de câmera (ex: "Wide establishing shot of...", "Cinematic medium shot of...", "Dramatic low-angle shot of...", "Over-the-shoulder shot of...").
   - Nas CENAS 1 a 5, reutilize de forma consistente a MESMA descrição física e vestimenta de "character_anchor" para o protagonista manter aparência idêntica!
   - Na CENA 6, descreva uma imagem final atmosférica e marcante que combine com o clima do nicho (ex.: corredor vazio na neblina no terror, horizonte calmo na autoajuda, arquivo misterioso na mesa no mistério).
   - NÃO coloque texto, letras ou marca d'água na imagem.
7. No campo "stock_query", informe 2 a 3 palavras simples em INGLÊS relacionadas ao ambiente.

FORMATO JSON EXATO:
{{
  "title": "Título magnético do vídeo (até 60 caracteres)",
  "bible_reference": "",
  "character_anchor": "Consistent English visual description of the protagonist (age, hair, exact clothing and colors)",
  "description": "Descrição envolvente curta para TikTok/Shorts/Reels",
  "hashtags": {tags_json},
  "scenes": [
    {{
      "narration": "Narração rica e bem ritmada da cena com 2 a 3 frases envolventes totalizando cerca de 30 palavras.",
      "image_prompt": "Wide cinematic shot featuring the exact protagonist from character_anchor in the scene, matching the exact mood and setting",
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
- NUNCA comece o vídeo com cumprimentos, apresentações de canal ("Olá, bem-vindos ao canal...") ou clichês batidos como "Você sabia que", "Na Bíblia existe", "Hoje vamos falar sobre", "Era uma vez", "Prepare-se para conhecer" ou "Essa história bíblica". O vídeo DEVE começar direto no gancho explosivo nos primeiros 2 segundos!
- NUNCA escreva frases telegráficas, robóticas ou curtas demais — desenvolva emoção, imagens mentais e ritmo humano.
- NUNCA use emojis, asteriscos, rubricas, títulos internos ou números de versículos entre parênteses dentro de "narration".
- NUNCA use "digite Amém" nem mencione nome de canal ou @handle na narração — no encerramento use apenas um convite neutro (ex.: "para mais histórias como essa") conforme o convite indicado abaixo.

REGRAS OBRIGATÓRIAS:
1. Retorne APENAS um JSON válido, sem nenhum texto fora do JSON.
2. Mantenha fidelidade histórica e bíblica às Escrituras, com tom respeitoso, emocionante, inspirador e adequado para todas as idades (sem violência gráfica ou sangue).
3. Crie EXATAMENTE 6 CENAS bem desenvolvidas (cada cena DEVE ter entre {words_per_scene_min} e {words_per_scene_max} palavras na narração, ou seja, 2 a 3 frases ricas e completas — totalizando pelo menos {target_words} palavras no roteiro inteiro):
   - Cena 1: Comece IMEDIATAMENTE com a frase de gancho explosivo (máx. 16-17 palavras, seguindo a FÓRMULA DO GANCHO acima) que cria curiosidade irresistível nos primeiros 3 segundos, seguida de 1 frase que puxa o espectador para dentro da cena.
   - Cena 2: Aprofundamento da tensão, do contexto ou do conflito que tornava a situação humanamente impossível.
   - Cena 3: Ponto de virada interior — fé, obediência, coragem ou estratégia inesperada diante do medo.
   - Cena 4: Clímax dramático — o instante exato da intervenção ou do livramento de Deus com riqueza sensorial.
   - Cena 5: Impacto imediato, consequência e transformação sobre o personagem e quem testemunhou.
   - Cena 6 (Reflexão e Mensagem Final): Traga uma aplicação profunda e atual para a vida de quem está assistindo hoje, feche com uma frase memorável e conclua naturalmente (SEM falar nome de canal) com este convite neutro: "{cta}"
4. No campo "bible_reference", informe a passagem bíblica exata (ex: "2 Samuel 23:20").
5. No campo "character_anchor", defina em INGLÊS a aparência visual fixa do protagonista principal (idade aproximada, rosto, cabelo/barba, cores e tecidos exatos da túnica/manto antigo e item marcante, ex.: "rugged Hebrew warrior in his 30s with dark beard, weathered olive wool cloak over cream linen tunic, leather belt, holding a wooden staff").
6. Em cada "image_prompt", escreva em INGLÊS uma descrição visual cinematográfica (28 a 50 palavras) retratando EXATAMENTE aquela cena:
   - Comece sempre pelo plano de câmera (ex: "Wide establishing shot of...", "Cinematic medium shot of...", "Dramatic low-angle shot of...", "Over-the-shoulder shot of...")
   - Nas CENAS 1 a 5, reutilize de forma consistente a MESMA descrição física e vestimenta definida em "character_anchor" para o protagonista manter aparência idêntica em todo o vídeo!
   - Na CENA 6 (Mensagem Final), descreva uma paisagem serena e majestosa ao amanhecer ou pôr do sol com raios dourados celestiais rompendo as nuvens sobre o cenário antigo.
   - NÃO coloque texto, letras ou objetos modernos na imagem.
7. No campo "stock_query", informe 2 a 3 palavras simples em INGLÊS relacionadas ao ambiente.

FORMATO JSON EXATO:
{{
  "title": "Título magnético da história bíblica (até 60 caracteres)",
  "bible_reference": "Livro Capítulo:Versículos",
  "character_anchor": "Consistent English visual description of the protagonist (age, hair/beard, exact ancient clothing and colors)",
  "description": "Descrição inspiradora curta para TikTok/Shorts/Reels",
  "hashtags": ["#historiasbiblicas", "#biblia", "#fe", "#deus", "#shorts"],
  "scenes": [
    {{
      "narration": "Narração bíblica rica e bem ritmada da cena com 2 a 3 frases envolventes totalizando cerca de 30 palavras.",
      "image_prompt": "Wide cinematic shot featuring the exact protagonist from character_anchor in the biblical scene, authentic ancient setting, dramatic golden lighting",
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


def _parse_script(
    topic: str,
    data: dict[str, Any],
    style: VisualStylePreset,
    narrative_angle_name: str = "",
    config: AppConfig | None = None,
) -> VideoScript:
    raw_scenes = data.get("scenes") or []
    if not raw_scenes:
        raise ValueError("A IA retornou um roteiro sem cenas.")

    character_anchor = re.sub(r"\s+", " ", str(data.get("character_anchor") or "").strip())

    scenes: list[Scene] = []
    for idx, item in enumerate(raw_scenes, start=1):
        narration = re.sub(r"\s+", " ", str(item.get("narration", "")).strip())
        if not narration:
            continue
        raw_prompt = str(item.get("image_prompt", topic)).strip()
        # Reforça consistência visual nas cenas 1 a 5 caso o modelo omita o character_anchor
        if character_anchor and idx <= 5:
            anchor_tokens = [w for w in re.findall(r"[a-zA-Z]{4,}", character_anchor.lower())][:4]
            prompt_lower = raw_prompt.lower()
            if anchor_tokens and not any(tok in prompt_lower for tok in anchor_tokens):
                raw_prompt = f"{raw_prompt}, protagonist appearance: {character_anchor}"
        styled_prompt = _apply_style_to_prompt(raw_prompt, style)
        stock_query = str(item.get("stock_query", "cinematic atmospheric scene")).strip()
        scenes.append(
            Scene(
                index=idx,
                narration=narration,
                image_prompt=styled_prompt,
                stock_query=stock_query,
            )
        )

    if not scenes:
        raise ValueError("Nenhuma cena válida com narração foi encontrada no JSON.")

    fallback_tags = (
        list(getattr(config, "default_hashtags", []) or [])
        if config
        else []
    ) or ["#historiasbiblicas", "#biblia", "#fe", "#deus", "#shorts"]
    hashtags = [
        h if str(h).startswith("#") else f"#{h}"
        for h in (data.get("hashtags") or fallback_tags)
    ]
    niche_key = (getattr(config, "niche_key", "biblico") if config else "biblico").strip().lower()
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
    clean_source = (source_text or "").strip()

    if clean_source:
        clipped = clean_source[:12000]
        return (
            f"Título/tema sugerido: {topic}\n"
            f"Fórmula de gancho inicial (0-3s): {hook_formula['name']}\n"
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
        f"Fórmula de gancho inicial (0-3s): {hook_formula['name']}\n"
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
            "A neve caía pesada sobre as montanhas de Judá quando um rugido ecoou do fundo de uma cisterna de pedra. "
            "Enquanto outros guerreiros recuavam diante do frio cortante e do perigo mortal, um único homem decidiu descer.",
            f"Wide establishing shot of snow falling heavily over ancient Judean rocky hills, {anchor} standing at the dark stone edge of a deep pit with mist rising below",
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
    custom_ctas = list(getattr(config, "cta_examples", []) or [])
    cta_variation = random.choice(custom_ctas) if custom_ctas else random.choice(CTA_VARIATIONS)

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
