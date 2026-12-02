from __future__ import annotations

import json
import random
import re
import time
from pathlib import Path
from typing import Any

import requests

from src.config import AppConfig
from src.models import Scene, VideoScript
from src.styles import VisualStylePreset, get_visual_style


BIBLICAL_TOPICS: list[str] = [
    "Daniel na cova dos leões",
    "Davi e o gigante Golias",
    "Moisés abrindo o Mar Vermelho",
    "Jonas e o grande peixe",
    "Jesus acalmando a tempestade no mar",
    "A coragem da rainha Ester diante do rei",
    "José vendido pelos irmãos até se tornar governador do Egito",
    "Elias e o fogo do céu no Monte Carmelo",
    "Sadraque, Mesaque e Abednego na fornalha ardente",
    "A construção da Arca de Noé e o grande dilúvio",
    "A pesca maravilhosa de Pedro no mar da Galileia",
    "A parábola do bom samaritano na estrada para Jericó",
    "Jesus multiplicando os cinco pães e dois peixes",
    "A queda das muralhas de Jericó com Josué",
    "Pedro andando sobre as águas ao encontro de Jesus",
    "O filho pródigo e o abraço do pai",
    "Gideão e os trezentos soldados contra o grande exército",
    "A cura do cego Bartimeu em Jericó",
    "A fé de Abraão no monte Moriá",
    "A ressurreição de Lázaro após quatro dias",
    "Paulo e Silas louvando na prisão durante o terremoto",
    "A fidelidade de Rute e Noemi nos campos de Belém",
    "A viúva de Sarepta e a botija de azeite que não acabou",
    "Jesus lavando os pés dos discípulos na última ceia",
]


def _build_system_prompt(style: VisualStylePreset, target_duration: int) -> str:
    target_words = max(135, int(target_duration * 2.15))
    words_per_scene_min = max(22, target_words // 7)
    words_per_scene_max = max(32, target_words // 5)

    return f"""Você é um roteirista premiado especialista em HISTÓRIAS BÍBLICAS emocionantes para vídeos verticais (YouTube Shorts, Instagram Reels e TikTok) em Português do Brasil.
Seu objetivo é criar uma narração envolvente, rica em detalhes emocionais e com excelente retenção, com duração aproximada de {target_duration} segundos (cerca de {target_words} palavras faladas no total).

DIREÇÃO DE ARTE OBRIGATÓRIA:
{style.llm_guidance}

REGRAS OBRIGATÓRIAS:
1. Retorne APENAS um JSON válido, sem texto fora do JSON.
2. Mantenha fidelidade histórica e bíblica aos fatos narrados na Bíblia, com tom respeitoso, profundo, emocionante e adequado para todas as idades (sem violência gráfica ou sangue).
3. Crie EXATAMENTE 6 CENAS bem desenvolvidas (cada cena deve ter entre {words_per_scene_min} e {words_per_scene_max} palavras na narração, ou seja, 2 a 3 frases bem construídas — NÃO escreva frases curtas demais nem apressadas!):
   - Cena 1 (Gancho + Cenário): Abre com uma frase impactante que prende a atenção nos primeiros segundos e situa o momento bíblico.
   - Cena 2 (A Provação / Tensão): Aprofunda a dificuldade, o medo ao redor e o peso do desafio que parecia impossível.
   - Cena 3 (A Escolha de Fé): Mostra a oração, coragem ou confiança silenciosa do personagem em Deus.
   - Cena 4 (O Clímax / O Milagre): Descreve com emoção o instante da intervenção divina.
   - Cena 5 (A Vitória e Testemunho): Mostra o desfecho poderoso e como aquilo transformou todos os que viram.
   - Cena 6 (Reflexão e Mensagem Final): Desenvolve uma reflexão tocante trazendo a lição dessa história para as lutas de quem está assistindo hoje, fecha com uma frase memorável de fé e um convite breve e natural (ex.: "Se essa palavra tocou o seu coração, escreva Amém nos comentários e envie para alguém que precisa de força hoje.").
4. No campo "narration", escreva SOMENTE texto falado em português natural, fluido e expressivo, sem emojis, sem asteriscos, sem rubricas e sem números de versículos entre parênteses.
5. No campo "bible_reference", informe a passagem bíblica principal (ex: "1 Samuel 17:45-50").
6. Em cada "image_prompt", escreva em INGLÊS uma descrição visual concisa e rica (25 a 45 palavras) retratando EXATAMENTE aquela cena:
   - Comece sempre pelo plano de câmera (ex: "Wide establishing shot of...", "Cinematic medium shot of...", "Dramatic low-angle shot of...")
   - Mantenha a aparência consistente do personagem principal (idade, cabelo/barba, vestimenta antiga) nas cenas 1 a 5
   - Na Cena 6 (Mensagem Final), descreva um amanhecer sereno e majestoso com nuvens douradas e raios de luz celestial sobre a paisagem antiga
   - NÃO coloque texto, letras ou objetos modernos na imagem
7. No campo "stock_query", informe 2 a 3 palavras simples em INGLÊS relacionadas ao cenário.

FORMATO JSON EXATO:
{{
  "title": "Título emocionante da história bíblica (até 60 caracteres)",
  "bible_reference": "Livro Capítulo:Versículos",
  "description": "Descrição inspiradora curta para Shorts/Reels/TikTok",
  "hashtags": ["#historiasbiblicas", "#biblia", "#fe", "#deus", "#shorts"],
  "scenes": [
    {{
      "narration": "Narração bíblica rica e bem ritmada da cena com 2 a 3 frases envolventes.",
      "image_prompt": "Wide cinematic shot of ancient biblical scene matching the narration, authentic ancient robes, dramatic golden lighting",
      "stock_query": "ancient desert light"
    }}
  ]
}}
"""


def pick_next_biblical_topic(history_path: Path | None = None) -> str:
    """Escolhe uma história bíblica inédita sem repetir as últimas geradas (usando historico.json)."""
    used: list[str] = []
    if history_path and history_path.exists():
        try:
            data = json.loads(history_path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                used = [str(item.get("topic", "")).strip().lower() for item in data if isinstance(item, dict)]
        except Exception:
            used = []

    available = [t for t in BIBLICAL_TOPICS if t.lower() not in used]
    if not available:
        # Todos já foram usados — reinicia o ciclo sorteando entre todos
        available = list(BIBLICAL_TOPICS)
    return random.choice(available)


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
    norm_topic = (topic or "").strip().lower()
    kept: list[dict[str, Any]] = []
    removed = 0
    for item in raw:
        if not isinstance(item, dict):
            continue
        vpath = str(item.get("video_path", "")).replace("\\", "/").lower()
        it_topic = str(item.get("topic", "")).strip().lower()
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


def _parse_script(topic: str, data: dict[str, Any], style: VisualStylePreset) -> VideoScript:
    raw_scenes = data.get("scenes") or []
    if not raw_scenes:
        raise ValueError("A IA retornou um roteiro bíblico sem cenas.")

    scenes: list[Scene] = []
    for idx, item in enumerate(raw_scenes, start=1):
        narration = re.sub(r"\s+", " ", str(item.get("narration", "")).strip())
        if not narration:
            continue
        raw_prompt = str(item.get("image_prompt", topic)).strip()
        styled_prompt = _apply_style_to_prompt(raw_prompt, style)
        stock_query = str(item.get("stock_query", "ancient desert sunset")).strip()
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

    hashtags = [
        h if str(h).startswith("#") else f"#{h}"
        for h in (data.get("hashtags") or ["#historiasbiblicas", "#biblia", "#fe", "#deus", "#shorts"])
    ]

    return VideoScript(
        topic=topic,
        title=str(data.get("title") or topic).strip(),
        bible_reference=str(data.get("bible_reference") or "").strip(),
        description=str(data.get("description") or topic).strip(),
        hashtags=hashtags,
        visual_style=f"{style.key}: {style.prompt_suffix}",
        scenes=scenes,
    )


def _generate_with_gemini(topic: str, config: AppConfig, style: VisualStylePreset) -> tuple[VideoScript, str]:
    if not config.gemini_api_key:
        raise RuntimeError(
            "GEMINI_API_KEY não configurada no arquivo .env. "
            "Crie uma chave gratuita em https://aistudio.google.com/apikey"
        )

    from google import genai
    from google.genai import types

    client = genai.Client(api_key=config.gemini_api_key)
    target_words = max(135, int(config.target_duration_seconds * 2.15))
    user_prompt = (
        f"História bíblica escolhida: {topic}\n"
        f"Duração alvo: {config.target_duration_seconds} segundos (escreva cerca de {target_words} palavras no total, "
        "divididas em 6 cenas bem desenvolvidas com 2 a 3 frases cada, incluindo uma reflexão final tocante na Cena 6)."
    )

    model_candidates: list[str] = [config.gemini_model]
    for fb in ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.8-flash", "gemini-3.5-flash"):
        if fb not in model_candidates:
            model_candidates.append(fb)

    last_err: Exception | None = None
    for model_name in model_candidates:
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=user_prompt,
                config=types.GenerateContentConfig(
                    system_instruction=_build_system_prompt(style, config.target_duration_seconds),
                    response_mime_type="application/json",
                    temperature=0.75,
                ),
            )
            if not response.text:
                raise RuntimeError(f"Gemini ({model_name}) retornou resposta vazia.")
            return _parse_script(topic, _extract_json(response.text), style), f"gemini ({model_name})"
        except Exception as exc:
            last_err = exc
            time.sleep(1.5)
            continue

    raise RuntimeError(f"Gemini falhou em todos os modelos ({', '.join(model_candidates)}): {last_err}")


def _generate_with_cloudflare_llm(
    topic: str, config: AppConfig, style: VisualStylePreset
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
    target_words = max(135, int(config.target_duration_seconds * 2.15))
    user_prompt = (
        f"História bíblica escolhida: {topic}\n"
        f"Duração alvo: {config.target_duration_seconds} segundos (cerca de {target_words} palavras no total "
        "em 6 cenas bem desenvolvidas, encerrando com uma reflexão inspiradora na Cena 6).\n"
        "Retorne APENAS o JSON válido."
    )
    resp = requests.post(
        f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/{model_name}",
        headers={
            "Authorization": f"Bearer {config.cloudflare_api_token}",
            "Content-Type": "application/json",
        },
        json={
            "temperature": 0.75,
            "max_tokens": 2200,
            "messages": [
                {"role": "system", "content": _build_system_prompt(style, config.target_duration_seconds)},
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
    return _parse_script(topic, _extract_json(content), style), "cloudflare (llama-3.3-70b)"


def _generate_with_groq(topic: str, config: AppConfig, style: VisualStylePreset) -> VideoScript:
    if not config.groq_api_key:
        raise RuntimeError("GROQ_API_KEY não configurada no arquivo .env.")

    target_words = max(135, int(config.target_duration_seconds * 2.15))
    user_prompt = (
        f"História bíblica escolhida: {topic}\n"
        f"Duração alvo: {config.target_duration_seconds} segundos (cerca de {target_words} palavras em 6 cenas).\n"
        "Retorne apenas o JSON válido."
    )

    resp = requests.post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {config.groq_api_key}",
            "Content-Type": "application/json",
        },
        json={
            "model": config.groq_model,
            "temperature": 0.75,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": _build_system_prompt(style, config.target_duration_seconds)},
                {"role": "user", "content": user_prompt},
            ],
        },
        timeout=60,
    )
    resp.raise_for_status()
    content = resp.json()["choices"][0]["message"]["content"]
    return _parse_script(topic, _extract_json(content), style)


def _generate_with_pollinations_text(topic: str, config: AppConfig, style: VisualStylePreset) -> VideoScript:
    target_words = max(135, int(config.target_duration_seconds * 2.15))
    user_prompt = (
        f"História bíblica escolhida: {topic}. "
        f"Crie uma narrativa inspiradora de cerca de {config.target_duration_seconds} segundos "
        f"({target_words} palavras) em exatamente 6 cenas com reflexão final na cena 6. Retorne APENAS o JSON válido."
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
                    "temperature": 0.75,
                    "messages": [
                        {"role": "system", "content": _build_system_prompt(style, config.target_duration_seconds)},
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
            return _parse_script(topic, _extract_json(content), style)
        except Exception as exc:
            last_err = exc
            if attempt < len(models_to_try):
                time.sleep(2.5 * attempt)

    raise RuntimeError(f"Pollinations LLM falhou: {last_err}")


def generate_demo_script(topic: str, style_key: str = "ilustracao") -> VideoScript:
    """História bíblica pronta em 6 cenas (~72s) com reflexão final tocante."""
    style = get_visual_style(style_key)
    clean_topic = topic.strip() or "Davi e o gigante Golias"
    raw_scenes = [
        (
            "Durante quarenta dias seguidos, o gigante Golias humilhou o exército de Israel no vale de Elá. "
            "Os soldados mais fortes tremiam de medo, e ninguém tinha coragem sequer de dar um passo à frente.",
            "Wide establishing shot of ancient Valley of Elah at golden hour, towering armored Philistine giant standing on a rocky hill opposite rows of fearful Israelite soldiers in distant tents",
            "ancient valley soldiers",
        ),
        (
            "Mas naquele dia chegou ao acampamento um jovem pastor de ovelhas chamado Davi. "
            "Ele não trazia espada nem escudo, apenas uma fé inabalável no Deus vivo que sempre o protegeu no campo.",
            "Medium cinematic shot of young shepherd boy David in simple beige linen tunic and leather sling bag looking across the rocky valley with quiet determination, warm golden sunset light",
            "young shepherd desert",
        ),
        (
            "O rei tentou vestir Davi com uma armadura pesada demais para ele, mas Davi recusou. "
            "Ele se abaixou junto ao riacho, escolheu cinco pedras lisas e caminhou sozinho em direção ao gigante.",
            "Cinematic medium-wide shot of young shepherd David kneeling beside a sparkling rocky stream in an ancient valley, picking smooth river stones while golden sunlight filters through dust",
            "ancient rocky stream",
        ),
        (
            "Golias riu ao ver um rapaz tão jovem, mas Davi declarou em alta voz: "
            "você vem contra mim com espada e lança, mas eu vou contra você em nome do Senhor dos Exércitos.",
            "Dramatic low-angle wide shot facing the massive Philistine warrior in bronze armor while young shepherd David stands bravely across the dusty battlefield holding a leather sling",
            "ancient battlefield sun",
        ),
        (
            "Bastou uma única pedra guiada pela mão de Deus. O que parecia invencível caiu por terra diante de todos, "
            "provando que a força do Senhor se aperfeiçoa exatamente onde termina a nossa capacidade.",
            "Over-the-shoulder wide shot of young shepherd David standing calmly on rocky ground looking over the defeated giant in ancient bronze armor as radiant golden sunbeams pierce the clouds",
            "golden sunbeams valley",
        ),
        (
            "Talvez hoje exista um gigante diante de você, tentando fazer você duvidar da sua fé. "
            "Lembre-se desta verdade: não olhe para o tamanho do gigante, olhe para o tamanho do seu Deus. "
            "Se essa mensagem falou com o seu coração, digite Amém nos comentários e compartilhe com quem precisa de força hoje.",
            "Majestic serene sunrise over ancient Judean hills, glowing golden clouds and brilliant heavenly sunbeams illuminating a peaceful misty landscape, inspiring spiritual atmosphere",
            "golden sunrise clouds",
        ),
    ]
    return VideoScript(
        topic=clean_topic,
        title="Davi e Golias: A Fé que Vence Gigantes",
        bible_reference="1 Samuel 17:45-50",
        description="Não olhe para o tamanho do gigante. Olhe para o tamanho do seu Deus.",
        hashtags=["#historiasbiblicas", "#daviegolias", "#biblia", "#fe", "#deus", "#shorts"],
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


def generate_script(topic: str, config: AppConfig, demo: bool = False) -> tuple[VideoScript, str]:
    """Gera o roteiro bíblico em 6 cenas (~72s) com failover automático entre Gemini, Cloudflare, Groq e Pollinations."""
    style = get_visual_style(config.visual_style)
    if demo:
        return generate_demo_script(topic, style_key=style.key), "demo-biblico"

    provider = config.resolve_llm_provider()
    attempts: list[str] = [provider]
    for fb in ("gemini", "cloudflare", "groq", "pollinations"):
        if fb not in attempts:
            attempts.append(fb)

    errors: list[str] = []
    for p in attempts:
        try:
            if p == "gemini" and config.gemini_api_key:
                return _generate_with_gemini(topic, config, style)
            if p == "cloudflare" and config.cloudflare_api_token:
                return _generate_with_cloudflare_llm(topic, config, style)
            if p == "groq" and config.groq_api_key:
                return _generate_with_groq(topic, config, style), f"groq ({config.groq_model})"
            if p == "pollinations":
                return _generate_with_pollinations_text(topic, config, style), "pollinations-llm (grátis)"
        except Exception as exc:
            errors.append(f"{p}: {exc}")
            continue

    raise RuntimeError(f"Nenhum provedor de roteiro conseguiu gerar a história. Detalhes: {' | '.join(errors)}")
