from __future__ import annotations

import base64
import hashlib
import random
import re
import time
from io import BytesIO
from pathlib import Path
from typing import Callable
from urllib.parse import quote

import requests
from PIL import Image, ImageDraw, ImageFilter

from src.config import AppConfig
from src.models import Scene, SceneAsset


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
# 1. GOOGLE AI (Gemini Image / Imagen — qualidade de cinema com GEMINI_API_KEY)
# =============================================================================
def _download_google_ai_image(
    scene: Scene,
    output_path: Path,
    config: AppConfig,
    on_status: StatusCallback | None = None,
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

    last_err: Exception | None = None
    for model_name in model_candidates:
        try:
            if on_status:
                on_status(f"Cena {scene.index}: gerando imagem por IA (Google {model_name})...")

            if "imagen" in model_name.lower():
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
                resp = client.models.generate_content(
                    model=model_name,
                    contents=(
                        "Generate a single vertical 9:16 cinematic image with zero text or letters. "
                        f"Scene description: {scene.image_prompt}"
                    ),
                    config=types.GenerateContentConfig(
                        response_modalities=["IMAGE"],
                        image_config=types.ImageConfig(aspect_ratio="9:16"),
                    ),
                )
                img_bytes: bytes | None = None
                for cand in (resp.candidates or []):
                    content = getattr(cand, "content", None)
                    for part in (getattr(content, "parts", None) or []):
                        inline = getattr(part, "inline_data", None)
                        if inline and getattr(inline, "data", None):
                            img_bytes = inline.data
                            break
                    if img_bytes:
                        break
                if not img_bytes:
                    raise RuntimeError(f"Google {model_name} não retornou imagem na resposta.")
                _save_jpeg_bytes(img_bytes, output_path)

            return SceneAsset(
                scene_index=scene.index,
                media_path=output_path,
                media_type="image",
                provider=f"google ({model_name})",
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
            payloads = [
                {"prompt": scene.image_prompt, "steps": 5},
            ]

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
) -> SceneAsset:
    """
    Gera imagem vertical 9:16 via Pollinations:
    - Com POLLINATIONS_API_KEY (grátis em https://enter.pollinations.ai): usa gen.pollinations.ai
      com modelos modernos (zimage, flux-2-pro, seedream-5.5), 60 RPM e sem marca d'água!
    - Sem chave: usa endpoint anônimo image.pollinations.ai respeitando janela gratuita.
    """
    seed = int(hashlib.md5(f"{scene.index}-{scene.image_prompt}".encode("utf-8")).hexdigest()[:8], 16) % 999_999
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

        video_path = output_dir / f"scene_{scene.index:02d}.mp4"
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


def generate_visuals(
    scenes: list[Scene],
    work_dir: Path,
    config: AppConfig,
    offline_fallback: bool = False,
    on_status: StatusCallback | None = None,
) -> list[SceneAsset]:
    """
    Gera as imagens/cenas usando cascata inteligente de IAs gratuitas com failover automático:
    Google AI (Gemini Image / Imagen) -> Cloudflare Workers AI (FLUX) -> Hugging Face (FLUX) -> Pollinations.
    Quando uma IA atinge o limite/cota, ela é marcada como esgotada e o pipeline muda automaticamente
    para a próxima IA configurada sem interromper a criação do vídeo.
    """
    visuals_dir = work_dir / "visuals"
    visuals_dir.mkdir(parents=True, exist_ok=True)

    cascade = config.resolve_visual_cascade()
    exhausted_providers: set[str] = set()
    used_pexels_ids: set[int] = set()
    assets: list[SceneAsset] = []

    if on_status and not offline_fallback:
        on_status(f"Cascata visual ativa: {' -> '.join(cascade)}")

    for scene in scenes:
        img_path = visuals_dir / f"scene_{scene.index:02d}.jpg"

        if offline_fallback:
            assets.append(
                _generate_stylized_fallback(scene, img_path, config.video_width, config.video_height)
            )
            continue

        # Em modo hybrid, alterna Pexels com a cascata de IA
        if config.visual_provider == "hybrid" and scene.index % 2 == 0:
            attempts = [p for p in cascade if p != "pexels"] + ["pexels"]
        else:
            attempts = list(cascade)

        asset: SceneAsset | None = None
        errors: list[str] = []

        for provider in attempts:
            if provider in exhausted_providers:
                continue
            try:
                if provider == "google":
                    asset = _download_google_ai_image(scene, img_path, config, on_status=on_status)
                    break
                if provider == "cloudflare":
                    asset = _download_cloudflare_image(scene, img_path, config, on_status=on_status)
                    break
                if provider == "huggingface":
                    asset = _download_huggingface_image(scene, img_path, config, on_status=on_status)
                    break
                if provider == "pexels":
                    asset = _download_pexels_asset(
                        scene, visuals_dir, config, used_pexels_ids, on_status=on_status
                    )
                    break
                if provider == "pollinations":
                    asset = _download_pollinations_image(scene, img_path, config, on_status=on_status)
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
                    on_status(f"⚠ {provider} falhou na cena {scene.index}; tentando próxima IA...")
                continue

        if asset is None:
            raise RuntimeError(
                f"Nenhuma IA da cascata conseguiu gerar a imagem da cena {scene.index}. "
                f"Detalhes: {' | '.join(errors)}"
            )

        assets.append(asset)

    return assets
