from __future__ import annotations

import json
import math
import os
import secrets
import time
import urllib.parse
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv


CREDENTIALS_DIR = Path("credentials")
TIKTOK_TOKEN_PATH = CREDENTIALS_DIR / "tiktok_token.json"
TIKTOK_STATE_PATH = CREDENTIALS_DIR / "tiktok_oauth_state.json"

TIKTOK_AUTH_URL = "https://www.tiktok.com/v2/auth/authorize/"
TIKTOK_TOKEN_URL = "https://open.tiktokapis.com/v2/oauth/token/"
TIKTOK_INBOX_INIT_URL = "https://open.tiktokapis.com/v2/post/publish/inbox/video/init/"
TIKTOK_DIRECT_INIT_URL = "https://open.tiktokapis.com/v2/post/publish/video/init/"
TIKTOK_USER_INFO_URL = "https://open.tiktokapis.com/v2/user/info/"


def _get_tiktok_env() -> dict[str, str]:
    load_dotenv()
    return {
        "client_key": os.getenv("TIKTOK_CLIENT_KEY", "").strip(),
        "client_secret": os.getenv("TIKTOK_CLIENT_SECRET", "").strip(),
        "redirect_uri": os.getenv("TIKTOK_REDIRECT_URI", "https://example.com/oauth/tiktok/callback").strip(),
        "publish_mode": os.getenv("TIKTOK_PUBLISH_MODE", "inbox").strip().lower(),  # inbox | direct
        "privacy_level": os.getenv("TIKTOK_PRIVACY_LEVEL", "SELF_ONLY").strip().upper(),
    }


def _load_token_data() -> dict[str, Any] | None:
    if not TIKTOK_TOKEN_PATH.exists():
        return None
    try:
        return json.loads(TIKTOK_TOKEN_PATH.read_text(encoding="utf-8"))
    except Exception:
        return None


def _save_token_data(data: dict[str, Any]) -> None:
    CREDENTIALS_DIR.mkdir(parents=True, exist_ok=True)
    TIKTOK_TOKEN_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def get_tiktok_status() -> dict[str, Any]:
    env = _get_tiktok_env()
    has_keys = bool(env["client_key"] and env["client_secret"])
    token_data = _load_token_data()
    connected = bool(token_data and token_data.get("access_token"))
    display_name = (token_data or {}).get("display_name", "")
    return {
        "has_keys": has_keys,
        "connected": connected,
        "display_name": display_name,
        "publish_mode": env["publish_mode"],
        "privacy_level": env["privacy_level"],
        "redirect_uri": env["redirect_uri"],
    }


def build_tiktok_auth_url() -> str:
    env = _get_tiktok_env()
    if not (env["client_key"] and env["client_secret"]):
        raise RuntimeError(
            "Configure TIKTOK_CLIENT_KEY e TIKTOK_CLIENT_SECRET no arquivo .env antes de conectar o TikTok."
        )
    state = secrets.token_urlsafe(24)
    CREDENTIALS_DIR.mkdir(parents=True, exist_ok=True)
    TIKTOK_STATE_PATH.write_text(json.dumps({"state": state, "created_at": time.time()}), encoding="utf-8")

    # No modo "inbox" (padrão no Sandbox), só exige video.upload — pedir video.publish sem Direct Post ativado gera erro de scope!
    if env["publish_mode"] == "direct":
        scopes = "user.info.basic,video.upload,video.publish"
    else:
        scopes = "user.info.basic,video.upload"

    params = {
        "client_key": env["client_key"],
        "scope": scopes,
        "response_type": "code",
        "redirect_uri": env["redirect_uri"],
        "state": state,
    }
    return f"{TIKTOK_AUTH_URL}?{urllib.parse.urlencode(params)}"


def complete_tiktok_oauth(code: str, state: str) -> dict[str, Any]:
    env = _get_tiktok_env()
    if TIKTOK_STATE_PATH.exists():
        saved_state = json.loads(TIKTOK_STATE_PATH.read_text(encoding="utf-8")).get("state")
        if saved_state and state != saved_state:
            raise RuntimeError("Estado OAuth inválido (CSRF mismatch). Tente conectar novamente.")

    resp = requests.post(
        TIKTOK_TOKEN_URL,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        data={
            "client_key": env["client_key"],
            "client_secret": env["client_secret"],
            "code": code,
            "grant_type": "authorization_code",
            "redirect_uri": env["redirect_uri"],
        },
        timeout=30,
    )
    resp.raise_for_status()
    token_data = resp.json()
    if "access_token" not in token_data:
        raise RuntimeError(f"TikTok não retornou access_token: {token_data}")

    token_data["expires_at"] = time.time() + int(token_data.get("expires_in", 86400)) - 120
    token_data["display_name"] = _fetch_display_name(token_data["access_token"])
    _save_token_data(token_data)
    return token_data


def complete_tiktok_oauth_from_url(pasted_value: str) -> dict[str, Any]:
    """Extrai code e state da URL completa colada da barra de endereço (ou do código direto) e conclui o OAuth."""
    raw = (pasted_value or "").strip()
    if not raw:
        raise ValueError("Cole a URL completa que abriu no navegador após clicar em Autorizar no TikTok.")

    if "code=" in raw:
        parsed = urllib.parse.urlparse(raw)
        qs = urllib.parse.parse_qs(parsed.query)
        code = (qs.get("code") or [""])[0]
        state = (qs.get("state") or [""])[0]
        err = (qs.get("error_description") or qs.get("error") or [""])[0]
        if err:
            raise RuntimeError(f"TikTok retornou erro na autorização: {err}")
        if not code:
            raise ValueError("Parâmetro 'code' não encontrado na URL colada.")
        return complete_tiktok_oauth(code=code, state=state)

    # Caso o usuário tenha colado apenas o código diretamente
    saved_state = ""
    if TIKTOK_STATE_PATH.exists():
        saved_state = json.loads(TIKTOK_STATE_PATH.read_text(encoding="utf-8")).get("state", "")
    return complete_tiktok_oauth(code=raw, state=saved_state)


def _fetch_display_name(access_token: str) -> str:
    try:
        r = requests.get(
            TIKTOK_USER_INFO_URL,
            headers={"Authorization": f"Bearer {access_token}"},
            params={"fields": "open_id,display_name"},
            timeout=15,
        )
        if r.status_code == 200:
            user = ((r.json().get("data") or {}).get("user")) or {}
            return str(user.get("display_name") or "Conta TikTok")
    except Exception:
        pass
    return "Conta TikTok"


def _get_valid_access_token() -> str:
    token_data = _load_token_data()
    if not token_data or not token_data.get("access_token"):
        raise RuntimeError(
            "Conta do TikTok não conectada. Abra o painel Web (aba Contas Conectadas) e clique em 'Conectar TikTok'."
        )

    if time.time() < float(token_data.get("expires_at", 0)):
        return str(token_data["access_token"])

    refresh_token = token_data.get("refresh_token")
    if not refresh_token:
        return str(token_data["access_token"])

    env = _get_tiktok_env()
    resp = requests.post(
        TIKTOK_TOKEN_URL,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        data={
            "client_key": env["client_key"],
            "client_secret": env["client_secret"],
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        },
        timeout=30,
    )
    resp.raise_for_status()
    refreshed = resp.json()
    if "access_token" not in refreshed:
        raise RuntimeError(f"Falha ao renovar token do TikTok: {refreshed}")

    refreshed["expires_at"] = time.time() + int(refreshed.get("expires_in", 86400)) - 120
    refreshed["display_name"] = token_data.get("display_name") or _fetch_display_name(refreshed["access_token"])
    _save_token_data(refreshed)
    return str(refreshed["access_token"])


def disconnect_tiktok() -> None:
    for p in (TIKTOK_TOKEN_PATH, TIKTOK_STATE_PATH):
        if p.exists():
            p.unlink()


def upload_to_tiktok(
    video_path: Path,
    caption: str,
    publish_mode: str | None = None,
    privacy_level: str | None = None,
) -> dict[str, Any]:
    """
    Faz upload oficial via TikTok Content Posting API v2 (FILE_UPLOAD em chunks):
    - mode='inbox' (padrão para apps sem auditoria): envia para a Caixa de Entrada/Rascunhos do app TikTok
      no celular com 1 toque para publicar.
    - mode='direct' (para apps auditados no TikTok Developer): publica diretamente na conta.
    """
    if not video_path.exists():
        raise FileNotFoundError(f"Vídeo não encontrado: {video_path}")

    env = _get_tiktok_env()
    mode = (publish_mode or env["publish_mode"] or "inbox").strip().lower()
    privacy = (privacy_level or env["privacy_level"] or "SELF_ONLY").strip().upper()
    access_token = _get_valid_access_token()

    video_size = video_path.stat().st_size
    # TikTok recomenda chunks entre 5MB e 64MB (para vídeos <= 15MB, envia em 1 único chunk!)
    chunk_size = video_size if video_size <= 20 * 1024 * 1024 else 10 * 1024 * 1024
    total_chunks = max(1, math.ceil(video_size / chunk_size))

    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json; charset=UTF-8",
    }

    if mode == "direct":
        init_url = TIKTOK_DIRECT_INIT_URL
        init_body = {
            "post_info": {
                "title": (caption or "História Bíblica")[:2200],
                "privacy_level": privacy,
                "disable_duet": False,
                "disable_comment": False,
                "disable_stitch": False,
            },
            "source_info": {
                "source": "FILE_UPLOAD",
                "video_size": video_size,
                "chunk_size": chunk_size,
                "total_chunk_count": total_chunks,
            },
        }
    else:
        init_url = TIKTOK_INBOX_INIT_URL
        init_body = {
            "source_info": {
                "source": "FILE_UPLOAD",
                "video_size": video_size,
                "chunk_size": chunk_size,
                "total_chunk_count": total_chunks,
            }
        }

    init_resp = requests.post(init_url, headers=headers, json=init_body, timeout=30)
    init_resp.raise_for_status()
    init_json = init_resp.json()
    err = init_json.get("error") or {}
    if err.get("code") and err.get("code") != "ok":
        raise RuntimeError(f"TikTok API erro ({err.get('code')}): {err.get('message')}")

    data = init_json.get("data") or {}
    upload_url = data.get("upload_url")
    publish_id = data.get("publish_id", "")
    if not upload_url:
        raise RuntimeError(f"TikTok não retornou upload_url: {init_json}")

    # Envia o MP4 em chunks exatos via PUT
    with open(video_path, "rb") as f:
        offset = 0
        while offset < video_size:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            end_byte = offset + len(chunk) - 1
            put_headers = {
                "Content-Type": "video/mp4",
                "Content-Length": str(len(chunk)),
                "Content-Range": f"bytes {offset}-{end_byte}/{video_size}",
            }
            put_resp = requests.put(upload_url, headers=put_headers, data=chunk, timeout=120)
            if put_resp.status_code not in (200, 201, 206):
                raise RuntimeError(f"Erro no upload de chunk TikTok ({put_resp.status_code}): {put_resp.text[:200]}")
            offset += len(chunk)

    # Salva sempre a legenda + hashtags em arquivo local (útil no modo inbox, onde a API do TikTok não aceita post_info)
    clean_caption = (caption or "História Bíblica").strip()[:2200]
    try:
        (video_path.parent / "tiktok_legenda.txt").write_text(clean_caption, encoding="utf-8")
    except Exception:
        pass

    return {
        "ok": True,
        "publish_id": publish_id,
        "mode": mode,
        "caption": clean_caption,
        "message": (
            "Enviado para a Caixa de Entrada/Rascunhos do TikTok. (A API 'inbox' do TikTok não aceita legenda; "
            "use o botão 'Copiar legenda' ou ative TIKTOK_PUBLISH_MODE=direct no .env.)"
            if mode == "inbox"
            else f"Publicado diretamente no TikTok com legenda e hashtags ({privacy})."
        ),
    }
