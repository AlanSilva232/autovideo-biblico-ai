from __future__ import annotations

import base64
import hashlib
import random
import re
import time
from io import BytesIO
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

import requests
from PIL import Image, ImageDraw, ImageFilter

from src.config import AppConfig
from src.models import Scene, SceneAsset, VisualShot
from src.styles import VISUAL_STYLES
from src.visual_shots import expand_scenes_to_shots


USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"

StatusCallback = Callable[[str], None]


class ProviderExhaustedError(RuntimeError):
    """Indica que o provedor atingiu limite/cota ou está sem autorização e deve ser pulado nas próximas cenas."""


def _is_quota_or_auth_error(text: str, status_code: int | None = None) -> bool:
    if status_code in (401, 402, 403, 429):
        return True
    upper = (text or "").upper()
    keywords = (
        "RESOURCE_EXHAUSTED",
        "QUOTA",
        "RATE_LIMIT",
        "RATE LIMIT",
        "TOO MANY REQUESTS",
        "FREE_LIMIT",
        "INSUFFICIENT",
        "CREDITS",
        "BILLING",
        "UNAUTHORIZED",
        "FORBIDDEN",
        "EXCEEDED",
    )
    return any(k in upper for k in keywords)


def _save_jpeg_bytes(raw_bytes: bytes, output_path: Path, trim_bottom_ratio: float = 0.0) -> None:
    img = Image.open(BytesIO(raw_bytes))
    img.verify()
    img = Image.open(BytesIO(raw_bytes)).convert("RGB")
    if trim_bottom_ratio > 0:
        w, h = img.size
        keep_h = int(h * (1.0 - trim_bottom_ratio))
        if keep_h >= 256:
            img = img.crop((0, 0, w, keep_h))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(output_path, format="JPEG", quality=95)


# =============================================================================
# 0. FOOOCUS-API (Google Colab GPU T4 grátis — Juggernaut XL + estilos Fooocus)
# =============================================================================
# Nota: os presets nativos do Fooocus usam slugs exatos (ex: "sai-3d-model").
# Para "3d", removemos "Fooocus V2 / Enhance / Masterpiece" porque eles empurram
# o Juggernaut XL de volta para fotorrealismo!
FOOOCUS_STYLE_MAP: dict[str, list[str]] = {
    "ilustracao": ["Fooocus V2", "sai-fantasy-art"],
    "realista": ["Fooocus V2", "Fooocus Photograph", "Fooocus Sharp", "sai-cinematic"],
    "3d": ["sai-3d-model"],
    "pintura": ["artstyle-renaissance"],
    "3d_sombrio": ["sai-3d-model", "mre-dark-dream"],
    "terror_gotico": ["mre-dark-dream", "mre-gloomy-art"],
    "noir": ["Fooocus V2", "sai-cinematic", "Fooocus Sharp"],
}

FOOOCUS_STYLE_PREFIX: dict[str, str] = {
    "3d": (
        "3D Pixar Disney animated movie still, DreamWorks CGI 3D animation, "
        "stylized 3D animated characters with expressive large eyes and smooth stylized features, "
        "vibrant cinematic 3D lighting, Octane render, "
    ),
    "3d_sombrio": (
        "Dark eerie 3D animated movie still in Coraline and Tim Burton dark Pixar CGI style, "
        "stylized 3D animated character with expressive haunted eyes, eerie midnight fog and dramatic dark shadows, "
        "cinematic horror 3D lighting, Octane render, "
    ),
    "terror_gotico": (
        "Dark gothic horror fantasy cinematic artwork, eerie haunting atmosphere, deep oppressive shadows, "
        "cold moonlight and fog, unsettling psychological thriller mood, "
    ),
    "noir": (
        "Moody cinematic neo-noir thriller film still, dramatic chiaroscuro shadows, misty night lighting, "
        "atmospheric suspense documentary cinematography, "
    ),
    "ilustracao": (
        "epic semi-realistic digital illustration, painterly brushstrokes, "
        "golden cinematic light rays, storybook concept art, "
    ),
    "pintura": (
        "dramatic classical Renaissance oil painting on canvas, visible rich oil brushstrokes, "
        "Caravaggio chiaroscuro golden lighting, "
    ),
    "realista": "",
}

FOOOCUS_STYLE_NEGATIVE: dict[str, str] = {
    "3d": (
        "photorealistic, realistic photo, live action, real human, real actor, "
        "realistic skin pores, DSLR photograph, film photography, 2d flat drawing, "
    ),
    "3d_sombrio": (
        "photorealistic, realistic photo, live action, real human, real actor, "
        "bright sunny cheerful daylight, pastel cute colors, DSLR photograph, 2d flat drawing, "
    ),
    "terror_gotico": "bright cheerful daylight, sunny beach, cartoon comedy, cute pastel, ",
    "noir": "bright sunny cheerful cartoon, pastel colors, anime, ",
    "ilustracao": "photograph, live action, DSLR, raw photo, ",
    "pintura": "photograph, live action, DSLR, 3d render, cgi, ",
    "realista": "cartoon, anime, 3d render, illustration, painting, ",
}

FOOOCUS_NEGATIVE_PROMPT = (
    "text, watermark, letters, signature, logo, split screen, collage, diptych, multiple panels, "
    "deformed face, ugly eyes, extra fingers, mutated hands, blurry, low quality, cropped head"
)

# Pesos calibrados por estilo para manter identidade (rosto + roupa/estilo) sem destruir a estética
FOOOCUS_CHARACTER_WEIGHTS: dict[str, dict[str, float]] = {
    "realista": {
        "faceswap_stop": 0.94,
        "faceswap_weight": 0.84,
        "char_ip_stop": 0.52,
        "char_ip_weight": 0.52,
        "scene_ip_stop": 0.58,
        "scene_ip_weight": 0.60,
    },
    "noir": {
        "faceswap_stop": 0.94,
        "faceswap_weight": 0.82,
        "char_ip_stop": 0.52,
        "char_ip_weight": 0.52,
        "scene_ip_stop": 0.58,
        "scene_ip_weight": 0.60,
    },
    "terror_gotico": {
        "faceswap_stop": 0.92,
        "faceswap_weight": 0.78,
        "char_ip_stop": 0.54,
        "char_ip_weight": 0.54,
        "scene_ip_stop": 0.58,
        "scene_ip_weight": 0.60,
    },
    "3d": {
        "faceswap_stop": 0.86,
        "faceswap_weight": 0.68,
        "char_ip_stop": 0.56,
        "char_ip_weight": 0.58,
        "scene_ip_stop": 0.60,
        "scene_ip_weight": 0.62,
    },
    "3d_sombrio": {
        "faceswap_stop": 0.86,
        "faceswap_weight": 0.68,
        "char_ip_stop": 0.56,
        "char_ip_weight": 0.58,
        "scene_ip_stop": 0.60,
        "scene_ip_weight": 0.62,
    },
    "ilustracao": {
        "faceswap_stop": 0.88,
        "faceswap_weight": 0.70,
        "char_ip_stop": 0.56,
        "char_ip_weight": 0.56,
        "scene_ip_stop": 0.60,
        "scene_ip_weight": 0.60,
    },
    "pintura": {
        "faceswap_stop": 0.86,
        "faceswap_weight": 0.68,
        "char_ip_stop": 0.56,
        "char_ip_weight": 0.56,
        "scene_ip_stop": 0.60,
        "scene_ip_weight": 0.60,
    },
}

CHARACTER_REF_FILENAME = "character_ref.jpg"


def _compute_story_seed(character_anchor: str, scenes: list[Scene]) -> int:
    """Seed base determinística por história para manter coerência de paleta/estilo entre shots."""
    basis = (character_anchor or "").strip() or (scenes[0].image_prompt if scenes else "story")
    return (int(hashlib.md5(basis.encode("utf-8")).hexdigest()[:8], 16) % 1_900_000_000) + 10_000


def _load_reference_jpeg_bytes(path: Path, max_side: int = 768) -> bytes:
    """Carrega imagem de referência redimensionada em JPEG RGB leve para envio às APIs."""
    with Image.open(path) as img:
        rgb = img.convert("RGB")
        w, h = rgb.size
        longest = max(w, h)
        if longest > max_side:
            scale = max_side / float(longest)
            rgb = rgb.resize((max(64, int(w * scale)), max(64, int(h * scale))), Image.Resampling.LANCZOS)
        buf = BytesIO()
        rgb.save(buf, format="JPEG", quality=90)
        return buf.getvalue()


def _encode_reference_data_uri(path: Path, max_side: int = 768) -> str:
    b64 = base64.b64encode(_load_reference_jpeg_bytes(path, max_side=max_side)).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"


def _strip_duplicate_style_suffix(prompt: str, style_key: str) -> str:
    """Remove o prompt_suffix longo de styles.py no Fooocus (que já usa FOOOCUS_STYLE_PREFIX + presets)."""
    cleaned = " ".join((prompt or "").split()).strip()
    preset = VISUAL_STYLES.get(style_key)
    if not preset:
        return cleaned
    suffix = " ".join(preset.prompt_suffix.split()).strip()
    if suffix and suffix.lower() in cleaned.lower():
        idx = cleaned.lower().find(suffix.lower())
        before = cleaned[:idx].rstrip(" ,.")
        after = cleaned[idx + len(suffix) :].lstrip(" ,.")
        cleaned = ", ".join(p for p in (before, after) if p)
    return cleaned.strip(" ,.")


def _build_character_ref_prompt(character_anchor: str, style_key: str, include_style_suffix: bool = False) -> str:
    anchor = " ".join((character_anchor or "").split()).strip().rstrip(".")
    base = (
        f"Front-facing chest-up character reference portrait of {anchor}, "
        "facing straight toward camera with clear unobstructed face, sharp eyes, calm neutral expression, "
        "upper body clothing and hair clearly visible, soft even cinematic lighting, simple softly blurred background, "
        "vertical 9:16 composition, no text, no watermark"
    )
    if include_style_suffix:
        preset = VISUAL_STYLES.get(style_key)
        if preset:
            return f"{base}, {preset.prompt_suffix}"
    return base


def _build_fooocus_image_prompts(
    *,
    style_key: str,
    config: AppConfig,
    has_protagonist: bool,
    character_ref_path: Path | None,
    prev_shot_path: Path | None,
    allow_faceswap: bool = True,
) -> tuple[list[dict[str, Any]], str]:
    """Monta a lista image_prompts (FaceSwap + ImagePrompt) para o Fooocus-API v2."""
    if not getattr(config, "character_consistency", True):
        return [], ""
    mode = (getattr(config, "fooocus_character_mode", "faceswap_ip") or "faceswap_ip").strip().lower()
    if mode == "off":
        return [], ""

    weights = FOOOCUS_CHARACTER_WEIGHTS.get(style_key, FOOOCUS_CHARACTER_WEIGHTS["3d"])
    prompts: list[dict[str, Any]] = []
    tags: list[str] = []

    has_char_ref = bool(has_protagonist and character_ref_path and is_valid_image_file(character_ref_path))
    has_prev_shot = bool(prev_shot_path and is_valid_image_file(prev_shot_path))

    if has_char_ref and character_ref_path is not None:
        if mode == "faceswap_ip" and allow_faceswap:
            prompts.append(
                {
                    "cn_img": _encode_reference_data_uri(character_ref_path, max_side=768),
                    "cn_stop": weights["faceswap_stop"],
                    "cn_weight": weights["faceswap_weight"],
                    "cn_type": "FaceSwap",
                }
            )
            tags.append("FaceSwap")

        # Para o Shot 2+ da mesma cena, usa o Shot 1 como ImagePrompt (trava cenário, luz e roupa do mesmo instante).
        # Para o Shot 1, usa o retrato-referência (trava roupa, cabelo e paleta).
        if has_prev_shot and prev_shot_path is not None:
            ip_stop = weights["scene_ip_stop"]
            ip_weight = weights["scene_ip_weight"]
            if not (mode == "faceswap_ip" and allow_faceswap):
                ip_stop = min(0.72, ip_stop + 0.08)
                ip_weight = min(0.76, ip_weight + 0.08)
            prompts.append(
                {
                    "cn_img": _encode_reference_data_uri(prev_shot_path, max_side=768),
                    "cn_stop": ip_stop,
                    "cn_weight": ip_weight,
                    "cn_type": "ImagePrompt",
                }
            )
            tags.append("SceneIP")
        else:
            ip_stop = weights["char_ip_stop"]
            ip_weight = weights["char_ip_weight"]
            if not (mode == "faceswap_ip" and allow_faceswap):
                ip_stop = min(0.68, ip_stop + 0.10)
                ip_weight = min(0.72, ip_weight + 0.12)
            prompts.append(
                {
                    "cn_img": _encode_reference_data_uri(character_ref_path, max_side=768),
                    "cn_stop": ip_stop,
                    "cn_weight": ip_weight,
                    "cn_type": "ImagePrompt",
                }
            )
            tags.append("CharIP")
    elif not has_protagonist and has_prev_shot and prev_shot_path is not None:
        prompts.append(
            {
                "cn_img": _encode_reference_data_uri(prev_shot_path, max_side=768),
                "cn_stop": weights["scene_ip_stop"],
                "cn_weight": weights["scene_ip_weight"],
                "cn_type": "ImagePrompt",
            }
        )
        tags.append("SceneIP")

    return prompts, "+".join(tags)


def test_fooocus_connection(base_url: str) -> dict[str, Any]:
    """Verifica se o servidor Fooocus-API no Colab está online e pronto para gerar."""
    url = (base_url or "").strip().rstrip("/")
    if not url or not url.startswith(("http://", "https://")):
        return {
            "ok": False,
            "message": "Informe uma URL válida começando com https:// (ex: https://xxxx.trycloudflare.com).",
        }

    headers = {"User-Agent": USER_AGENT, "Accept": "application/json, text/plain, */*"}
    details: list[str] = []
    for path in ("/ping", "/docs"):
        try:
            resp = requests.get(f"{url}{path}", headers=headers, timeout=(6, 10))
            if resp.status_code == 200:
                return {"ok": True, "url": url, "message": f"Fooocus-API online e pronto na GPU! ({path} OK)"}
            details.append(f"{path} -> HTTP {resp.status_code}")
            # 530/502/503 significa que o túnel Cloudflare caiu ou ainda está conectando
            if resp.status_code in (502, 503, 530):
                break
        except requests.exceptions.Timeout:
            details.append(f"{path} -> tempo esgotado (timeout)")
            break
        except requests.exceptions.ConnectionError as exc:
            details.append(f"{path} -> erro de conexão ({str(exc)[:120]})")
            break
        except Exception as exc:
            details.append(f"{path} -> {type(exc).__name__}: {str(exc)[:120]}")

    detail_str = f" Detalhe: {' | '.join(details)}" if details else ""
    return {
        "ok": False,
        "url": url,
        "message": (
            "Não foi possível conectar ao Fooocus. Verifique se a Célula 2 do Colab ainda está rodando "
            "e se o link foi copiado inteiro." + detail_str
        ),
    }


def _post_fooocus_request(
    *,
    base_url: str,
    endpoint_path: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    on_status: StatusCallback | None = None,
    retry_5xx_once: bool = True,
) -> bytes:
    """Executa chamada POST no Fooocus-API e devolve os bytes brutos da imagem."""
    endpoint = f"{base_url}{endpoint_path}"
    max_tries = 2 if retry_5xx_once else 1
    for attempt in range(1, max_tries + 1):
        resp = requests.post(endpoint, headers=headers, json=payload, timeout=240)
        if resp.status_code == 530:
            raise ProviderExhaustedError("Túnel Fooocus Colab offline/desconectado (HTTP 530).")
        if resp.status_code in (502, 503, 504):
            if attempt < max_tries:
                if on_status:
                    on_status(f"⚠ Fooocus retornou HTTP {resp.status_code}; aguardando 15s e tentando novamente...")
                time.sleep(15.0)
                continue
            raise ProviderExhaustedError(f"Túnel Fooocus Colab offline/desconectado (HTTP {resp.status_code}).")
        resp.raise_for_status()
        items = resp.json()
        if not isinstance(items, list) or not items:
            raise RuntimeError(f"Fooocus retornou resposta inesperada: {resp.text[:160]}")

        first = items[0]
        b64_data = first.get("base64")
        if b64_data:
            if "," in b64_data and b64_data.startswith("data:"):
                b64_data = b64_data.split(",", 1)[1]
            return base64.b64decode(b64_data)
        if first.get("url"):
            img_url = str(first["url"])
            if img_url.startswith("/"):
                img_url = f"{base_url}{img_url}"
            dl = requests.get(img_url, headers={"User-Agent": USER_AGENT}, timeout=60)
            dl.raise_for_status()
            return dl.content
        raise RuntimeError(f"Fooocus não retornou base64 nem url: {first}")
    raise RuntimeError("Fooocus não retornou imagem.")


def _download_fooocus_image(
    scene: Scene,
    output_path: Path,
    config: AppConfig,
    on_status: StatusCallback | None = None,
    *,
    shot_index: int = 1,
    character_ref_path: Path | None = None,
    prev_shot_path: Path | None = None,
    base_seed: int | None = None,
    has_protagonist: bool = True,
    runtime_state: dict[str, Any] | None = None,
    is_character_ref: bool = False,
) -> SceneAsset:
    base_url = (config.fooocus_api_url or "").strip().rstrip("/")
    if not base_url:
        raise ProviderExhaustedError("FOOOCUS_API_URL não configurada.")

    state = runtime_state if runtime_state is not None else {}
    style_key = (config.visual_style or "3d").strip().lower()
    style_selections = FOOOCUS_STYLE_MAP.get(style_key, FOOOCUS_STYLE_MAP["3d"])
    style_prefix = FOOOCUS_STYLE_PREFIX.get(style_key, "")
    style_neg = FOOOCUS_STYLE_NEGATIVE.get(style_key, "")
    niche_neg = (
        "modern clothes, modern buildings, "
        if getattr(config, "niche_key", "biblico") == "biblico"
        else ""
    )
    clean_scene_prompt = _strip_duplicate_style_suffix(scene.image_prompt, style_key)
    full_prompt = f"{style_prefix}{clean_scene_prompt}".strip()
    full_negative = f"{style_neg}{niche_neg}{FOOOCUS_NEGATIVE_PROMPT}".strip()
    # CFG mais alto (6.5) nos modos 3D/gótico/pintura obriga o Juggernaut XL a obedecer o estilo estilizado
    cfg_scale = 6.5 if style_key in ("3d", "3d_sombrio", "terror_gotico", "pintura") else 4.0
    if base_seed is not None:
        seed = (int(base_seed) + scene.index * 17 + shot_index) % 2_000_000_000
    else:
        seed = int(hashlib.md5(f"{scene.index}-{shot_index}-{clean_scene_prompt}".encode("utf-8")).hexdigest()[:8], 16) % 2_000_000_000

    base_payload: dict[str, Any] = {
        "prompt": full_prompt,
        "negative_prompt": full_negative,
        "style_selections": style_selections,
        "performance_selection": config.fooocus_performance or "Speed",
        "aspect_ratios_selection": "768*1344",
        "image_number": 1,
        "image_seed": seed,
        "sharpness": 2.0,
        "guidance_scale": cfg_scale,
        "refiner_model_name": "None",
        "save_meta": False,
        "require_base64": True,
    }
    headers = {
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
    }

    ip_allowed = not is_character_ref and not state.get("fooocus_ip_unsupported")
    allow_faceswap = not state.get("fooocus_faceswap_failed")
    image_prompts, ip_tag = (
        _build_fooocus_image_prompts(
            style_key=style_key,
            config=config,
            has_protagonist=has_protagonist,
            character_ref_path=character_ref_path,
            prev_shot_path=prev_shot_path,
            allow_faceswap=allow_faceswap,
        )
        if ip_allowed
        else ([], "")
    )

    last_err: Exception | None = None
    # 1) Tenta com consistência visual (FaceSwap + ImagePrompt) via endpoint v2
    if image_prompts:
        ip_variants: list[tuple[list[dict[str, Any]], str]] = [(image_prompts, ip_tag)]
        has_fs = any(p.get("cn_type") == "FaceSwap" for p in image_prompts)
        if has_fs:
            ip_only_prompts, ip_only_tag = _build_fooocus_image_prompts(
                style_key=style_key,
                config=config,
                has_protagonist=has_protagonist,
                character_ref_path=character_ref_path,
                prev_shot_path=prev_shot_path,
                allow_faceswap=False,
            )
            if ip_only_prompts:
                ip_variants.append((ip_only_prompts, ip_only_tag))

        ip_endpoint = str(state.get("fooocus_ip_endpoint") or "/v2/generation/text-to-image-with-ip")
        for variant_prompts, variant_tag in ip_variants:
            used_fs = any(p.get("cn_type") == "FaceSwap" for p in variant_prompts)
            payload_ip = dict(base_payload)
            payload_ip["image_prompts"] = variant_prompts
            try:
                if on_status:
                    on_status(
                        f"Cena {scene.index} ({output_path.stem}): gerando imagem 9:16 no Fooocus Colab "
                        f"({config.fooocus_performance}, {variant_tag})..."
                    )
                try:
                    raw_bytes = _post_fooocus_request(
                        base_url=base_url,
                        endpoint_path=ip_endpoint,
                        payload=payload_ip,
                        headers=headers,
                        on_status=on_status,
                        retry_5xx_once=True,
                    )
                except requests.exceptions.HTTPError as http_exc:
                    code = http_exc.response.status_code if http_exc.response is not None else 0
                    if code == 404 and ip_endpoint == "/v2/generation/text-to-image-with-ip":
                        alt_ep = "/v2/generation/image-prompt"
                        raw_bytes = _post_fooocus_request(
                            base_url=base_url,
                            endpoint_path=alt_ep,
                            payload=payload_ip,
                            headers=headers,
                            on_status=on_status,
                            retry_5xx_once=False,
                        )
                        state["fooocus_ip_endpoint"] = alt_ep
                    else:
                        raise

                _save_jpeg_bytes(raw_bytes, output_path)
                return SceneAsset(
                    scene_index=scene.index,
                    media_path=output_path,
                    media_type="image",
                    provider=f"fooocus ({config.fooocus_performance}, {variant_tag})",
                )
            except ProviderExhaustedError:
                raise
            except requests.exceptions.ConnectionError as exc:
                raise ProviderExhaustedError(f"Não foi possível conectar ao Fooocus Colab: {exc}") from exc
            except requests.exceptions.HTTPError as http_exc:
                code = http_exc.response.status_code if http_exc.response is not None else 0
                last_err = http_exc
                if used_fs and code in (400, 422, 500):
                    state["fooocus_faceswap_failed"] = True
                    if on_status:
                        on_status(
                            f"⚠ Fooocus FaceSwap retornou HTTP {code} (rosto estilizado/não detectado); "
                            "mantendo consistência via ImagePrompt..."
                        )
                    continue
                if code in (404, 405, 422, 500):
                    state["fooocus_ip_unsupported"] = True
                    if on_status:
                        on_status(
                            f"⚠ Fooocus ImagePrompt indisponível (HTTP {code}); seguindo com texto-para-imagem padrão..."
                        )
                    break
            except Exception as exc:
                last_err = exc
                if used_fs:
                    state["fooocus_faceswap_failed"] = True
                    if on_status:
                        on_status(
                            f"⚠ Fooocus FaceSwap falhou ({str(exc)[:110]}); reduzindo para 1 adaptador (ImagePrompt)..."
                        )
                    continue
                state["fooocus_ip_unsupported"] = True
                if on_status:
                    on_status(
                        f"⚠ Fooocus ImagePrompt falhou ({str(exc)[:110]}); seguindo com texto-para-imagem padrão..."
                    )
                break

    # 2) Caminho padrão / fallback: /v1/generation/text-to-image
    for attempt in range(1, 3):
        try:
            if on_status:
                if is_character_ref:
                    on_status(
                        f"Criando retrato-referência do protagonista no Fooocus Colab ({config.fooocus_performance})..."
                    )
                else:
                    on_status(
                        f"Cena {scene.index} ({output_path.stem}): gerando imagem 9:16 no Fooocus Colab ({config.fooocus_performance})..."
                    )
            raw_bytes = _post_fooocus_request(
                base_url=base_url,
                endpoint_path="/v1/generation/text-to-image",
                payload=base_payload,
                headers=headers,
                on_status=on_status,
                retry_5xx_once=True,
            )
            _save_jpeg_bytes(raw_bytes, output_path)
            return SceneAsset(
                scene_index=scene.index,
                media_path=output_path,
                media_type="image",
                provider=f"fooocus ({config.fooocus_performance})",
            )
        except ProviderExhaustedError:
            raise
        except requests.exceptions.ConnectionError as exc:
            raise ProviderExhaustedError(f"Não foi possível conectar ao Fooocus Colab: {exc}") from exc
        except Exception as exc:
            last_err = exc
            if attempt < 2:
                time.sleep(3.0)

    raise RuntimeError(f"Fooocus falhou na cena {scene.index}: {last_err}")


# =============================================================================
# 1. GOOGLE AI (Gemini Image / Imagen — qualidade de cinema com GEMINI_API_KEY)
# =============================================================================
def _download_google_ai_image(
    scene: Scene,
    output_path: Path,
    config: AppConfig,
    on_status: StatusCallback | None = None,
    *,
    character_ref_path: Path | None = None,
    prev_shot_path: Path | None = None,
    has_protagonist: bool = True,
    is_character_ref: bool = False,
) -> SceneAsset:
    if not config.gemini_api_key:
        raise ProviderExhaustedError("GEMINI_API_KEY não configurada.")

    from google import genai
    from google.genai import types

    client = genai.Client(api_key=config.gemini_api_key)
    model_candidates: list[str] = [config.google_image_model]
    for fallback_model in ("gemini-3.1-flash-image", "gemini-3.1-flash-lite-image", "gemini-2.5-flash-image", "imagen-3.0-generate-002"):
        if fallback_model not in model_candidates:
            model_candidates.append(fallback_model)

    use_refs = bool(not is_character_ref and getattr(config, "character_consistency", True))
    has_char_ref = bool(use_refs and has_protagonist and character_ref_path and is_valid_image_file(character_ref_path))
    has_prev_shot = bool(use_refs and prev_shot_path and is_valid_image_file(prev_shot_path))

    last_err: Exception | None = None
    for model_name in model_candidates:
        try:
            ref_tag = ""
            if "imagen" in model_name.lower():
                if on_status:
                    msg = (
                        f"Criando retrato-referência do protagonista (Google {model_name})..."
                        if is_character_ref
                        else f"Cena {scene.index}: gerando imagem por IA (Google {model_name})..."
                    )
                    on_status(msg)
                resp = client.models.generate_images(
                    model=model_name,
                    prompt=scene.image_prompt,
                    config=types.GenerateImagesConfig(
                        number_of_images=1,
                        aspect_ratio="9:16",
                        output_mime_type="image/jpeg",
                    ),
                )
                generated = resp.generated_images or []
                if not generated or not generated[0].image or not generated[0].image.image_bytes:
                    raise RuntimeError(f"Google {model_name} não retornou bytes de imagem.")
                _save_jpeg_bytes(generated[0].image.image_bytes, output_path)
            else:
                contents_payload: Any
                if has_char_ref or has_prev_shot:
                    parts: list[Any] = []
                    instructions: list[str] = []
                    if has_char_ref and character_ref_path is not None:
                        parts.append(
                            types.Part.from_bytes(
                                data=_load_reference_jpeg_bytes(character_ref_path, max_side=1024),
                                mime_type="image/jpeg",
                            )
                        )
                        instructions.append(
                            "Image 1 is the protagonist character reference: keep the EXACT SAME person "
                            "(identical face, age, hair, beard, skin tone, clothing colors, and art style)."
                        )
                        ref_tag = "CharRef"
                    if has_prev_shot and prev_shot_path is not None:
                        img_num = len(parts) + 1
                        parts.append(
                            types.Part.from_bytes(
                                data=_load_reference_jpeg_bytes(prev_shot_path, max_side=1024),
                                mime_type="image/jpeg",
                            )
                        )
                        instructions.append(
                            f"Image {img_num} is the previous shot of the exact same moment: keep the same location, "
                            "color palette, clothing, and lighting while shifting to the new camera framing below."
                        )
                        ref_tag = f"{ref_tag}+SceneRef" if ref_tag else "SceneRef"
                    parts.append(
                        " ".join(instructions)
                        + " Generate a single vertical 9:16 cinematic image with zero text, letters, or watermarks. "
                        f"New shot description: {scene.image_prompt}"
                    )
                    contents_payload = parts
                else:
                    contents_payload = (
                        "Generate a single vertical 9:16 cinematic image with zero text or letters. "
                        f"Scene description: {scene.image_prompt}"
                    )

                text_only_payload = (
                    "Generate a single vertical 9:16 cinematic image with zero text or letters. "
                    f"Scene description: {scene.image_prompt}"
                )
                attempt_payloads: list[tuple[Any, str]] = (
                    [(contents_payload, ref_tag), (text_only_payload, "")]
                    if (has_char_ref or has_prev_shot)
                    else [(text_only_payload, "")]
                )

                img_bytes: bytes | None = None
                used_tag = ""
                inner_err: Exception | None = None
                for req_payload, req_tag in attempt_payloads:
                    try:
                        if on_status:
                            if is_character_ref:
                                on_status(f"Criando retrato-referência do protagonista (Google {model_name})...")
                            else:
                                suffix = f", {req_tag}" if req_tag else ""
                                on_status(f"Cena {scene.index}: gerando imagem por IA (Google {model_name}{suffix})...")

                        resp = client.models.generate_content(
                            model=model_name,
                            contents=req_payload,
                            config=types.GenerateContentConfig(
                                response_modalities=["IMAGE"],
                                image_config=types.ImageConfig(aspect_ratio="9:16"),
                            ),
                        )
                        for cand in (resp.candidates or []):
                            content = getattr(cand, "content", None)
                            for part in (getattr(content, "parts", None) or []):
                                inline = getattr(part, "inline_data", None)
                                if inline and getattr(inline, "data", None):
                                    img_bytes = inline.data
                                    break
                            if img_bytes:
                                break
                        if img_bytes:
                            used_tag = req_tag
                            break
                        inner_err = RuntimeError(f"Google {model_name} não retornou imagem na resposta.")
                    except Exception as req_exc:
                        inner_err = req_exc
                        msg_up = str(req_exc).upper()
                        if _is_quota_or_auth_error(str(req_exc)) or "NOT_FOUND" in msg_up or "UNSUPPORTED" in msg_up:
                            raise
                        continue
                if not img_bytes:
                    raise inner_err or RuntimeError(f"Google {model_name} não retornou imagem na resposta.")
                ref_tag = used_tag
                _save_jpeg_bytes(img_bytes, output_path)

            provider_str = f"google ({model_name}, {ref_tag})" if ref_tag else f"google ({model_name})"
            return SceneAsset(
                scene_index=scene.index,
                media_path=output_path,
                media_type="image",
                provider=provider_str,
            )
        except Exception as exc:
            err_msg = str(exc)
            last_err = exc
            if _is_quota_or_auth_error(err_msg):
                # Se a cota diária/minuto da chave acabou, tenta próximo modelo apenas se for erro de modelo;
                # erro de cota/billing esgota o provedor para fazer failover rápido.
                if "NOT_FOUND" not in err_msg.upper() and "UNSUPPORTED" not in err_msg.upper():
                    raise ProviderExhaustedError(f"Google AI atingiu limite/cota: {err_msg[:180]}") from exc
            # Se o modelo específico não está disponível na chave, tenta o próximo modelo da lista
            continue

    raise ProviderExhaustedError(f"Google AI indisponível: {last_err}")


# =============================================================================
# 2. CLOUDFLARE WORKERS AI (Leonardo Lucid Origin 9:16 + FLUX.1-schnell — GRÁTIS!)
# =============================================================================
def _resolve_cloudflare_account_id(config: AppConfig) -> str:
    if config.cloudflare_account_id:
        return config.cloudflare_account_id
    resp = requests.get(
        "https://api.cloudflare.com/client/v4/accounts",
        headers={"Authorization": f"Bearer {config.cloudflare_api_token}", "User-Agent": USER_AGENT},
        timeout=20,
    )
    if _is_quota_or_auth_error(resp.text, resp.status_code):
        raise ProviderExhaustedError(f"Cloudflare token inválido/sem permissão ({resp.status_code}).")
    resp.raise_for_status()
    accounts = resp.json().get("result") or []
    if not accounts:
        raise ProviderExhaustedError("Nenhuma conta Cloudflare encontrada para este token.")
    config.cloudflare_account_id = str(accounts[0]["id"])
    return config.cloudflare_account_id


def _download_cloudflare_image(
    scene: Scene,
    output_path: Path,
    config: AppConfig,
    on_status: StatusCallback | None = None,
    *,
    shot_index: int = 1,
    base_seed: int | None = None,
) -> SceneAsset:
    if not config.cloudflare_api_token:
        raise ProviderExhaustedError("CLOUDFLARE_API_TOKEN não configurado.")

    account_id = _resolve_cloudflare_account_id(config)
    headers = {
        "Authorization": f"Bearer {config.cloudflare_api_token}",
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
    }

    # Tenta o modelo configurado (ex: Leonardo Lucid Origin 9:16 nativo) e fallback para FLUX.1-schnell
    model_queue: list[str] = [config.cloudflare_image_model]
    if "@cf/black-forest-labs/flux-1-schnell" not in model_queue:
        model_queue.append("@cf/black-forest-labs/flux-1-schnell")

    seed = ((int(base_seed) + scene.index * 17 + shot_index) % 999_999) if base_seed is not None else None

    last_err: Exception | None = None
    for model_name in model_queue:
        short_name = model_name.split("/")[-1]
        if on_status:
            on_status(f"Cena {scene.index}: gerando imagem por IA (Cloudflare {short_name})...")

        url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/{model_name}"
        if "lucid-origin" in model_name or "phoenix" in model_name:
            payloads = [
                {"prompt": scene.image_prompt, "width": 768, "height": 1344, "steps": 20},
                {"prompt": scene.image_prompt},
            ]
        else:
            payloads = (
                [
                    {"prompt": scene.image_prompt, "steps": 6, "seed": seed},
                    {"prompt": scene.image_prompt, "steps": 5},
                ]
                if seed is not None
                else [{"prompt": scene.image_prompt, "steps": 5}]
            )

        for idx, payload in enumerate(payloads):
            try:
                resp = requests.post(url, headers=headers, json=payload, timeout=90)
                if _is_quota_or_auth_error(resp.text, resp.status_code):
                    raise ProviderExhaustedError(
                        f"Cloudflare Workers AI atingiu limite/autenticação ({resp.status_code}): {resp.text[:160]}"
                    )
                if resp.status_code == 400 and idx + 1 < len(payloads):
                    continue
                resp.raise_for_status()

                ctype = resp.headers.get("content-type", "").lower()
                if "image" in ctype:
                    raw_bytes = resp.content
                else:
                    data = resp.json()
                    b64_img = (data.get("result") or {}).get("image")
                    if not b64_img:
                        raise RuntimeError(f"Cloudflare não retornou campo result.image: {resp.text[:160]}")
                    raw_bytes = base64.b64decode(b64_img)

                _save_jpeg_bytes(raw_bytes, output_path)
                return SceneAsset(
                    scene_index=scene.index,
                    media_path=output_path,
                    media_type="image",
                    provider=f"cloudflare ({short_name})",
                )
            except ProviderExhaustedError:
                raise
            except Exception as exc:
                last_err = exc

    raise RuntimeError(f"Cloudflare falhou na cena {scene.index}: {last_err}")


# =============================================================================
# 3. HUGGING FACE INFERENCE ROUTER (FLUX.1-schnell via fal-ai / hf-inference)
# =============================================================================
def _download_huggingface_image(
    scene: Scene,
    output_path: Path,
    config: AppConfig,
    on_status: StatusCallback | None = None,
) -> SceneAsset:
    if not config.huggingface_api_key:
        raise ProviderExhaustedError("HUGGINGFACE_API_KEY não configurada.")

    headers = {
        "Authorization": f"Bearer {config.huggingface_api_key}",
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
    }

    # Rota moderna do Hugging Face Inference Providers (fal-ai FLUX.1-schnell em 9:16)
    url = "https://router.huggingface.co/fal-ai/fal-ai/flux/schnell"
    payload = {
        "prompt": scene.image_prompt,
        "image_size": "portrait_16_9",
        "num_inference_steps": 4,
    }

    last_err: Exception | None = None
    for attempt in range(1, 3):
        try:
            if on_status:
                on_status(f"Cena {scene.index}: gerando imagem por IA (Hugging Face FLUX)...")
            resp = requests.post(url, headers=headers, json=payload, timeout=120)

            if resp.status_code == 503 and attempt == 1:
                if on_status:
                    on_status(f"Cena {scene.index}: modelo Hugging Face aquecendo (12s)...")
                time.sleep(12.0)
                continue

            if _is_quota_or_auth_error(resp.text, resp.status_code):
                raise ProviderExhaustedError(
                    f"Hugging Face exige créditos/PRO ou atingiu limite ({resp.status_code}): {resp.text[:160]}"
                )

            resp.raise_for_status()
            ctype = resp.headers.get("content-type", "").lower()
            if "image" in ctype:
                raw_bytes = resp.content
            else:
                imgs = resp.json().get("images") or []
                img_url = imgs[0].get("url") if imgs else None
                if not img_url:
                    raise RuntimeError(f"Hugging Face não retornou URL de imagem: {resp.text[:160]}")
                ir = requests.get(img_url, timeout=60)
                ir.raise_for_status()
                raw_bytes = ir.content

            _save_jpeg_bytes(raw_bytes, output_path)
            return SceneAsset(
                scene_index=scene.index,
                media_path=output_path,
                media_type="image",
                provider="huggingface-flux",
            )
        except ProviderExhaustedError:
            raise
        except Exception as exc:
            last_err = exc
            if attempt < 2:
                time.sleep(3.0)

    raise RuntimeError(f"Hugging Face falhou na cena {scene.index}: {last_err}")


# =============================================================================
# 4. POLLINATIONS (gen.pollinations.ai com chave grátis: zimage/flux em 9:16; ou fallback sem chave)
# =============================================================================
def _download_pollinations_image(
    scene: Scene,
    output_path: Path,
    config: AppConfig,
    on_status: StatusCallback | None = None,
    max_attempts: int = 6,
    *,
    shot_index: int = 1,
    base_seed: int | None = None,
) -> SceneAsset:
    """
    Gera imagem vertical 9:16 via Pollinations:
    - Com POLLINATIONS_API_KEY (grátis em https://enter.pollinations.ai): usa gen.pollinations.ai
      com modelos modernos (zimage, flux-2-pro, seedream-5.5), 60 RPM e sem marca d'água!
    - Sem chave: usa endpoint anônimo image.pollinations.ai respeitando janela gratuita.
    """
    if base_seed is not None:
        seed = (int(base_seed) + scene.index * 17 + shot_index) % 999_999
    else:
        seed = int(hashlib.md5(f"{scene.index}-{shot_index}-{scene.image_prompt}".encode("utf-8")).hexdigest()[:8], 16) % 999_999
    has_key = bool(config.pollinations_api_key)
    max_prompt_len = 900 if has_key else 380
    clean_prompt = " ".join(scene.image_prompt.split())[:max_prompt_len]
    encoded_prompt = quote(clean_prompt, safe="")

    headers = {"User-Agent": USER_AGENT}
    if has_key:
        model_name = config.pollinations_model or "zimage"
        url = (
            f"https://gen.pollinations.ai/image/{encoded_prompt}"
            f"?model={quote(model_name, safe='')}&width=768&height=1344&seed={seed}&nologo=true"
        )
        headers["Authorization"] = f"Bearer {config.pollinations_api_key}"
        provider_label = f"pollinations ({model_name})"
    else:
        url = (
            f"https://image.pollinations.ai/prompt/{encoded_prompt}"
            f"?width=768&height=1344&seed={seed}&nologo=true"
        )
        provider_label = "pollinations-free"

    last_error: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            if on_status:
                on_status(f"Cena {scene.index}: gerando imagem por IA ({provider_label})...")
            resp = requests.get(url, headers=headers, timeout=90)

            if resp.status_code in (401, 403) and has_key:
                raise ProviderExhaustedError(f"Chave Pollinations inválida/sem permissão ({resp.status_code}).")

            if resp.status_code in (402, 429):
                if has_key and "RETRY AFTER" not in resp.text.upper():
                    raise ProviderExhaustedError(
                        f"Pollinations sem saldo Pollen ou limite atingido ({resp.status_code}): {resp.text[:160]}"
                    )
                wait_s = 46
                match = re.search(r"Retry after (\d+)s", resp.text, re.IGNORECASE)
                if match:
                    wait_s = int(match.group(1)) + 2
                if attempt < max_attempts:
                    if on_status:
                        on_status(f"Cena {scene.index}: aguardando janela gratuita Pollinations ({wait_s}s)...")
                    time.sleep(wait_s)
                    continue
                raise ProviderExhaustedError(f"Pollinations atingiu limite ({resp.status_code}).")

            resp.raise_for_status()
            ctype = resp.headers.get("content-type", "")
            if "image" not in ctype.lower():
                raise RuntimeError(f"Resposta inesperada ({ctype}): {resp.text[:160]}")

            trim = 0.0 if has_key else 0.065
            _save_jpeg_bytes(resp.content, output_path, trim_bottom_ratio=trim)
            return SceneAsset(
                scene_index=scene.index,
                media_path=output_path,
                media_type="image",
                provider=provider_label,
            )
        except ProviderExhaustedError:
            raise
        except Exception as exc:
            last_error = exc
            if attempt < max_attempts:
                time.sleep(4.0 * attempt)

    raise RuntimeError(f"Pollinations falhou na cena {scene.index}: {last_error}")


def _pick_best_pexels_video_file(video_files: list[dict]) -> str | None:
    mp4s = [vf for vf in video_files if vf.get("file_type") == "video/mp4" and vf.get("link")]
    if not mp4s:
        return None

    def score(vf: dict) -> tuple[int, int]:
        w = int(vf.get("width") or 0)
        h = int(vf.get("height") or 0)
        is_portrait = 1 if h >= w else 0
        dist = abs(h - 1440)
        return (is_portrait, -dist)

    return str(max(mp4s, key=score)["link"])


def _download_pexels_asset(
    scene: Scene,
    output_dir: Path,
    config: AppConfig,
    used_ids: set[int],
    on_status: StatusCallback | None = None,
    output_path: Path | None = None,
) -> SceneAsset:
    if not config.pexels_api_key:
        raise ProviderExhaustedError("PEXELS_API_KEY não configurada.")

    if on_status:
        on_status(f"Cena {scene.index}: buscando vídeo vertical no Pexels ('{scene.stock_query}')...")

    headers = {"Authorization": config.pexels_api_key, "User-Agent": USER_AGENT}
    resp = requests.get(
        "https://api.pexels.com/videos/search",
        headers=headers,
        params={"query": scene.stock_query, "orientation": "portrait", "per_page": 10},
        timeout=30,
    )
    if _is_quota_or_auth_error(resp.text, resp.status_code):
        raise ProviderExhaustedError(f"Pexels atingiu limite/auth ({resp.status_code}).")
    resp.raise_for_status()

    for video in (resp.json().get("videos") or []):
        vid_id = int(video.get("id", 0))
        if vid_id in used_ids:
            continue
        link = _pick_best_pexels_video_file(video.get("video_files") or [])
        if not link:
            continue

        video_path = output_path or (output_dir / f"scene_{scene.index:02d}.mp4")
        video_path.parent.mkdir(parents=True, exist_ok=True)
        with requests.get(link, headers={"User-Agent": USER_AGENT}, stream=True, timeout=90) as r:
            r.raise_for_status()
            with open(video_path, "wb") as f:
                for chunk in r.iter_content(chunk_size=1024 * 128):
                    if chunk:
                        f.write(chunk)
        used_ids.add(vid_id)
        return SceneAsset(
            scene_index=scene.index,
            media_path=video_path,
            media_type="video",
            provider="pexels-video",
        )

    raise RuntimeError(f"Nenhum vídeo vertical encontrado no Pexels para '{scene.stock_query}'.")


def _generate_stylized_fallback(
    scene: Scene,
    output_path: Path,
    width: int,
    height: int,
) -> SceneAsset:
    """Fallback visual local usado apenas no modo --offline."""
    palettes = [
        ((24, 18, 12), (82, 54, 24), (255, 212, 71)),
        ((16, 20, 38), (44, 58, 96), (255, 206, 98)),
        ((28, 16, 14), (96, 48, 26), (255, 168, 66)),
        ((18, 24, 28), (38, 72, 78), (240, 214, 122)),
        ((26, 18, 30), (74, 42, 68), (255, 210, 102)),
    ]
    top_rgb, bottom_rgb, accent_rgb = palettes[(scene.index - 1) % len(palettes)]

    img = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(img)
    for y in range(height):
        ratio = y / max(height - 1, 1)
        r = int(top_rgb[0] + (bottom_rgb[0] - top_rgb[0]) * ratio)
        g = int(top_rgb[1] + (bottom_rgb[1] - top_rgb[1]) * ratio)
        b = int(top_rgb[2] + (bottom_rgb[2] - top_rgb[2]) * ratio)
        draw.line([(0, y), (width, y)], fill=(r, g, b))

    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)
    rng = random.Random(scene.index * 1337)
    for _ in range(18):
        radius = rng.randint(60, 280)
        cx = rng.randint(-60, width + 60)
        cy = rng.randint(100, height - 150)
        alpha = rng.randint(24, 75)
        odraw.ellipse(
            [(cx - radius, cy - radius), (cx + radius, cy + radius)],
            fill=(accent_rgb[0], accent_rgb[1], accent_rgb[2], alpha),
        )
    overlay = overlay.filter(ImageFilter.GaussianBlur(radius=42))
    composed = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    composed.save(output_path, format="JPEG", quality=92)
    return SceneAsset(
        scene_index=scene.index,
        media_path=output_path,
        media_type="image",
        provider="local-fallback",
    )


class MissingVisualsError(RuntimeError):
    """Imagens esperadas ainda não existem (ex.: fila do Fooocus incompleta)."""

    def __init__(self, missing: list[VisualShot], visuals_dir: Path):
        self.missing = missing
        self.visuals_dir = visuals_dir
        names = ", ".join(shot.filename for shot in missing)
        super().__init__(f"Faltam {len(missing)} imagem(ns) em {visuals_dir}: {names}")


def is_valid_image_file(path: Path) -> bool:
    """True apenas para arquivo de imagem legível e não vazio."""
    try:
        if not path.is_file() or path.stat().st_size <= 0:
            return False
        with Image.open(path) as img:
            img.verify()
        with Image.open(path) as img:
            width, height = img.size
        return width >= 64 and height >= 64
    except Exception:
        return False


def expected_visual_path(work_dir: Path, shot: VisualShot, shots_per_scene: int) -> Path:
    """Caminho estável do shot. Com 1 shot/cena, mantém o nome legado."""
    visuals_dir = work_dir / "visuals"
    if shots_per_scene <= 1:
        return visuals_dir / f"scene_{shot.scene_index:02d}.jpg"
    return visuals_dir / shot.filename


def collect_existing_visuals(
    scenes: list[Scene],
    work_dir: Path,
    config: AppConfig,
    character_anchor: str = "",
) -> tuple[list[SceneAsset], list[VisualShot]]:
    """Retorna (assets_existentes, shots_faltantes) sem chamar nenhuma IA."""
    shots_per_scene = max(1, int(getattr(config, "visual_shots_per_scene", 2) or 2))
    shots = expand_scenes_to_shots(scenes, shots_per_scene, character_anchor)
    assets: list[SceneAsset] = []
    missing: list[VisualShot] = []
    for shot in shots:
        path = expected_visual_path(work_dir, shot, shots_per_scene)
        # Compatibilidade: projeto antigo com 1 imagem/cena pode suprir o shot 1.
        legacy = work_dir / "visuals" / f"scene_{shot.scene_index:02d}.jpg"
        if shots_per_scene > 1 and shot.shot_index == 1 and not is_valid_image_file(path) and is_valid_image_file(legacy):
            path = legacy
        if is_valid_image_file(path):
            assets.append(
                SceneAsset(
                    scene_index=shot.scene_index,
                    media_path=path,
                    media_type="image",
                    provider="existing",
                    shot_index=shot.shot_index,
                    image_prompt=shot.image_prompt,
                )
            )
        else:
            missing.append(shot)
    return assets, missing


def _shot_as_scene(shot: VisualShot) -> Scene:
    return Scene(
        index=shot.scene_index,
        narration=shot.narration,
        image_prompt=shot.image_prompt,
        stock_query=shot.stock_query,
        has_protagonist=shot.has_protagonist,
    )


def _ensure_character_reference(
    *,
    provider: str,
    visuals_dir: Path,
    character_anchor: str,
    config: AppConfig,
    story_seed: int,
    force: bool,
    runtime_state: dict[str, Any],
    on_status: StatusCallback | None = None,
) -> Path | None:
    """Garante (ou reaproveita) visuals/character_ref.jpg para travar rosto e roupa entre todas as cenas."""
    if not getattr(config, "character_consistency", True):
        return None
    if provider == "fooocus" and (getattr(config, "fooocus_character_mode", "faceswap_ip") or "").strip().lower() == "off":
        return None
    clean_anchor = " ".join((character_anchor or "").split()).strip()
    if len(clean_anchor) < 10:
        return None

    ref_path = visuals_dir / CHARACTER_REF_FILENAME
    if not force and is_valid_image_file(ref_path):
        if not runtime_state.get("char_ref_logged"):
            runtime_state["char_ref_logged"] = True
            if on_status:
                on_status(f"Retrato-referência do protagonista carregado ({CHARACTER_REF_FILENAME}).")
        return ref_path

    if runtime_state.get("char_ref_attempted"):
        return ref_path if is_valid_image_file(ref_path) else None

    runtime_state["char_ref_attempted"] = True
    style_key = (config.visual_style or "3d").strip().lower()
    ref_scene = Scene(
        index=0,
        narration="",
        image_prompt=_build_character_ref_prompt(
            clean_anchor,
            style_key,
            include_style_suffix=(provider != "fooocus"),
        ),
        stock_query="",
        has_protagonist=True,
    )
    try:
        if provider == "fooocus":
            _download_fooocus_image(
                ref_scene,
                ref_path,
                config,
                on_status=on_status,
                shot_index=0,
                base_seed=story_seed,
                has_protagonist=True,
                runtime_state=runtime_state,
                is_character_ref=True,
            )
        elif provider == "google":
            _download_google_ai_image(
                ref_scene,
                ref_path,
                config,
                on_status=on_status,
                has_protagonist=True,
                is_character_ref=True,
            )
        else:
            return None

        if is_valid_image_file(ref_path):
            runtime_state["char_ref_logged"] = True
            if on_status:
                on_status(
                    f"Retrato-referência do protagonista pronto ({CHARACTER_REF_FILENAME}) — "
                    "identidade travada para as próximas cenas."
                )
            return ref_path
    except ProviderExhaustedError:
        runtime_state["char_ref_attempted"] = False
        raise
    except Exception as exc:
        if on_status:
            on_status(f"⚠ Não foi possível gerar retrato-referência ({exc}); seguindo com consistência padrão.")
    return None


def generate_visuals(
    scenes: list[Scene],
    work_dir: Path,
    config: AppConfig,
    offline_fallback: bool = False,
    on_status: StatusCallback | None = None,
    character_anchor: str = "",
    force: bool = False,
    only_existing: bool = False,
) -> list[SceneAsset]:
    """
    Gera/reaproveita os shots visuais (padrão: 6 cenas x 2 = 12 imagens) usando cascata com failover:
    Fooocus Colab -> Cloudflare Workers AI -> Pollinations -> Google AI -> Hugging Face.

    - Arquivo válido já existente é reaproveitado (retomada/Fooocus), salvo force=True.
    - only_existing=True nunca chama IA: levanta MissingVisualsError se faltar imagem.
    - Com CHARACTER_CONSISTENCY=true, cria visuals/character_ref.jpg (retrato-âncora) e usa
      FaceSwap + ImagePrompt no Fooocus e condicionamento multimodal no Gemini para manter o
      mesmo rosto, roupa e iluminação de cena em cena.
    """
    visuals_dir = work_dir / "visuals"
    visuals_dir.mkdir(parents=True, exist_ok=True)

    shots_per_scene = max(1, int(getattr(config, "visual_shots_per_scene", 2) or 2))
    shots = expand_scenes_to_shots(scenes, shots_per_scene, character_anchor)

    if only_existing:
        assets, missing = collect_existing_visuals(scenes, work_dir, config, character_anchor)
        if missing:
            raise MissingVisualsError(missing, visuals_dir)
        if on_status:
            on_status(f"Imagens importadas completas: {len(assets)}/{len(shots)} shots reaproveitados.")
        return assets

    cascade = config.resolve_visual_cascade()
    exhausted_providers: set[str] = set()
    used_pexels_ids: set[int] = set()
    assets: list[SceneAsset] = []
    story_seed = _compute_story_seed(character_anchor, scenes)
    runtime_state: dict[str, Any] = {}
    scene_first_shot_paths: dict[int, Path] = {}
    fallback_protagonist_ref: Path | None = None
    char_ref_path_existing = visuals_dir / CHARACTER_REF_FILENAME
    char_ref_path: Path | None = (
        char_ref_path_existing if (not force and is_valid_image_file(char_ref_path_existing)) else None
    )

    if on_status and not offline_fallback:
        cons_note = ", consistência de personagem ON" if getattr(config, "character_consistency", True) else ""
        on_status(f"Cascata visual ativa: {' -> '.join(cascade)} ({len(shots)} shots{cons_note})")

    for shot in shots:
        scene = _shot_as_scene(shot)
        img_path = expected_visual_path(work_dir, shot, shots_per_scene)

        if not force and is_valid_image_file(img_path):
            if on_status:
                on_status(
                    f"Cena {shot.scene_index} shot {shot.shot_index}: imagem existente reaproveitada ({img_path.name})."
                )
            if shot.shot_index == 1:
                scene_first_shot_paths[shot.scene_index] = img_path
            if shot.has_protagonist and fallback_protagonist_ref is None:
                fallback_protagonist_ref = img_path
            assets.append(
                SceneAsset(
                    scene_index=shot.scene_index,
                    media_path=img_path,
                    media_type="image",
                    provider="existing",
                    shot_index=shot.shot_index,
                    image_prompt=shot.image_prompt,
                )
            )
            continue

        # Projeto antigo: scene_XX.jpg válido supre o primeiro shot.
        legacy = visuals_dir / f"scene_{shot.scene_index:02d}.jpg"
        if (
            not force
            and shots_per_scene > 1
            and shot.shot_index == 1
            and is_valid_image_file(legacy)
        ):
            scene_first_shot_paths[shot.scene_index] = legacy
            if shot.has_protagonist and fallback_protagonist_ref is None:
                fallback_protagonist_ref = legacy
            assets.append(
                SceneAsset(
                    scene_index=shot.scene_index,
                    media_path=legacy,
                    media_type="image",
                    provider="existing-legacy",
                    shot_index=shot.shot_index,
                    image_prompt=shot.image_prompt,
                )
            )
            continue

        if offline_fallback:
            asset = _generate_stylized_fallback(scene, img_path, config.video_width, config.video_height)
            asset.shot_index = shot.shot_index
            asset.image_prompt = shot.image_prompt
            assets.append(asset)
            continue

        # Em modo hybrid, alterna Pexels com a cascata de IA por cena.
        if config.visual_provider == "hybrid" and shot.scene_index % 2 == 0 and shot.shot_index == 1:
            attempts = [p for p in cascade if p != "pexels"] + ["pexels"]
        else:
            attempts = list(cascade)

        prev_shot_path = scene_first_shot_paths.get(shot.scene_index) if shot.shot_index > 1 else None
        asset: SceneAsset | None = None
        errors: list[str] = []

        for provider in attempts:
            if provider in exhausted_providers:
                continue
            try:
                if provider in ("fooocus", "google") and shot.has_protagonist and char_ref_path is None:
                    char_ref_path = _ensure_character_reference(
                        provider=provider,
                        visuals_dir=visuals_dir,
                        character_anchor=character_anchor,
                        config=config,
                        story_seed=story_seed,
                        force=force,
                        runtime_state=runtime_state,
                        on_status=on_status,
                    )

                active_char_ref = char_ref_path or fallback_protagonist_ref

                if provider == "fooocus":
                    asset = _download_fooocus_image(
                        scene,
                        img_path,
                        config,
                        on_status=on_status,
                        shot_index=shot.shot_index,
                        character_ref_path=active_char_ref,
                        prev_shot_path=prev_shot_path,
                        base_seed=story_seed,
                        has_protagonist=shot.has_protagonist,
                        runtime_state=runtime_state,
                    )
                    break
                if provider == "google":
                    asset = _download_google_ai_image(
                        scene,
                        img_path,
                        config,
                        on_status=on_status,
                        character_ref_path=active_char_ref,
                        prev_shot_path=prev_shot_path,
                        has_protagonist=shot.has_protagonist,
                    )
                    break
                if provider == "cloudflare":
                    asset = _download_cloudflare_image(
                        scene,
                        img_path,
                        config,
                        on_status=on_status,
                        shot_index=shot.shot_index,
                        base_seed=story_seed,
                    )
                    break
                if provider == "huggingface":
                    asset = _download_huggingface_image(scene, img_path, config, on_status=on_status)
                    break
                if provider == "pexels":
                    asset = _download_pexels_asset(
                        scene,
                        visuals_dir,
                        config,
                        used_pexels_ids,
                        on_status=on_status,
                        output_path=img_path.with_suffix(".mp4"),
                    )
                    break
                if provider == "pollinations":
                    asset = _download_pollinations_image(
                        scene,
                        img_path,
                        config,
                        on_status=on_status,
                        shot_index=shot.shot_index,
                        base_seed=story_seed,
                    )
                    break
            except ProviderExhaustedError as exc:
                exhausted_providers.add(provider)
                errors.append(f"{provider}: {exc}")
                if on_status:
                    on_status(
                        f"⚠ {provider} indisponível/limite atingido; pulando para a próxima IA da cascata..."
                    )
                continue
            except Exception as exc:
                errors.append(f"{provider}: {exc}")
                if on_status:
                    on_status(
                        f"⚠ {provider} falhou na cena {shot.scene_index} shot {shot.shot_index}; tentando próxima IA..."
                    )
                continue

        if asset is None:
            raise RuntimeError(
                f"Nenhuma IA da cascata conseguiu gerar a imagem da cena {shot.scene_index} "
                f"shot {shot.shot_index}. Detalhes: {' | '.join(errors)}"
            )

        if asset.media_type == "image" and is_valid_image_file(asset.media_path):
            if shot.shot_index == 1:
                scene_first_shot_paths[shot.scene_index] = asset.media_path
            if shot.has_protagonist and fallback_protagonist_ref is None:
                fallback_protagonist_ref = asset.media_path

        asset.shot_index = shot.shot_index
        asset.image_prompt = shot.image_prompt
        assets.append(asset)

    return assets
