from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


YOUTUBE_SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]

CREDENTIALS_DIR = Path("credentials")
CLIENT_SECRET_PATH = CREDENTIALS_DIR / "youtube_client_secret.json"
TOKEN_PATH = CREDENTIALS_DIR / "youtube_token.json"


def _resolve_yt_paths(credentials_dir: Path | None = None) -> tuple[Path, Path, Path, Path]:
    cdir = Path(credentials_dir) if credentials_dir is not None else CREDENTIALS_DIR
    secret = cdir / "youtube_client_secret.json"
    if not secret.exists() and CLIENT_SECRET_PATH.exists():
        secret = CLIENT_SECRET_PATH
    token = cdir / "youtube_token.json"
    meta = cdir / "youtube_channel.json"
    return cdir, secret, token, meta


def _load_credentials(credentials_dir: Path | None = None):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    _cdir, _secret, token_path, _meta = _resolve_yt_paths(credentials_dir)
    if not token_path.exists():
        return None
    creds = Credentials.from_authorized_user_file(str(token_path), YOUTUBE_SCOPES)
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        token_path.write_text(creds.to_json(), encoding="utf-8")
    return creds


def get_youtube_status(credentials_dir: Path | None = None) -> dict[str, Any]:
    _cdir, secret_path, token_path, meta_file = _resolve_yt_paths(credentials_dir)
    has_secret = secret_path.exists()
    connected = False
    channel_title = ""
    error = ""

    if token_path.exists():
        try:
            creds = _load_credentials(credentials_dir)
            if creds and creds.valid:
                connected = True
                if meta_file.exists():
                    channel_title = json.loads(meta_file.read_text(encoding="utf-8")).get("title", "")
        except Exception as exc:
            error = str(exc)

    return {
        "has_client_secret": has_secret,
        "connected": connected,
        "channel_title": channel_title,
        "client_secret_path": str(secret_path.resolve()),
        "error": error,
    }


def authorize_youtube(credentials_dir: Path | None = None) -> dict[str, Any]:
    """Abre o fluxo oficial OAuth2 do Google no navegador e salva o token localmente para este perfil."""
    cdir, secret_path, token_path, meta_file = _resolve_yt_paths(credentials_dir)
    if not secret_path.exists():
        raise FileNotFoundError(
            f"Arquivo '{secret_path}' não encontrado. "
            "Baixe o JSON de credenciais OAuth (App para computador) no Google Cloud Console e salve em credentials/youtube_client_secret.json."
        )

    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build

    cdir.mkdir(parents=True, exist_ok=True)
    flow = InstalledAppFlow.from_client_secrets_file(str(secret_path), YOUTUBE_SCOPES)
    # "select_account consent" obriga o Google a exibir o seletor de Conta de Marca / Canal do YouTube!
    creds = flow.run_local_server(
        port=0,
        prompt="select_account consent",
        authorization_prompt_message="Abrindo login oficial do YouTube no navegador...",
        success_message="YouTube conectado com sucesso! Você já pode fechar esta aba e voltar ao AutoVideo AI Studio.",
    )
    token_path.write_text(creds.to_json(), encoding="utf-8")

    channel_title = ""
    check_error = ""
    try:
        youtube = build("youtube", "v3", credentials=creds)
        res = youtube.channels().list(part="snippet", mine=True).execute()
        items = res.get("items") or []
        if items:
            channel_title = items[0]["snippet"].get("title") or "Canal YouTube conectado"
    except Exception as exc:
        check_error = str(exc)

    if not channel_title:
        if token_path.exists():
            token_path.unlink()
        extra = f" (Detalhe: {check_error[:180]})" if check_error else ""
        raise RuntimeError(
            "A conta escolhida no login não tinha um canal do YouTube vinculado (youtubeSignupRequired). "
            "Na tela do Google, após escolher seu e-mail, selecione o canal / Conta de Marca desejado "
            f"e tente novamente.{extra}"
        )

    meta_file.write_text(
        json.dumps({"title": channel_title}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return {"connected": True, "channel_title": channel_title}


def disconnect_youtube(credentials_dir: Path | None = None) -> None:
    _cdir, _secret, token_path, meta_file = _resolve_yt_paths(credentials_dir)
    for p in (token_path, meta_file):
        if p.exists():
            p.unlink()


def verify_youtube_connection(credentials_dir: Path | None = None) -> dict[str, Any]:
    """Testa de verdade na YouTube Data API v3 se o token OAuth está válido e qual canal está logado."""
    _cdir, secret_path, token_path, meta_file = _resolve_yt_paths(credentials_dir)
    if not token_path.exists():
        return {
            "ok": False,
            "connected": False,
            "has_client_secret": secret_path.exists(),
            "channel_title": "",
            "error": "Não conectado (nenhum token salvo para este perfil).",
        }

    try:
        creds = _load_credentials(credentials_dir)
        if not creds or not creds.valid:
            return {
                "ok": False,
                "connected": False,
                "has_client_secret": secret_path.exists(),
                "channel_title": "",
                "error": "Token inválido ou expirado. Clique em Conectar para logar novamente.",
            }

        from googleapiclient.discovery import build

        youtube = build("youtube", "v3", credentials=creds)
        res = youtube.channels().list(part="snippet", mine=True).execute()
        items = res.get("items") or []
        if not items:
            return {
                "ok": False,
                "connected": False,
                "has_client_secret": secret_path.exists(),
                "channel_title": "",
                "error": "Token Google válido, mas nenhum canal do YouTube encontrado nessa conta.",
            }

        snippet = items[0].get("snippet") or {}
        channel_title = str(snippet.get("title") or "Canal YouTube conectado")
        custom_url = str(snippet.get("customUrl") or "")
        channel_id = str(items[0].get("id") or "")
        meta_file.write_text(
            json.dumps(
                {"title": channel_title, "custom_url": custom_url, "channel_id": channel_id},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        return {
            "ok": True,
            "connected": True,
            "has_client_secret": secret_path.exists(),
            "channel_title": channel_title,
            "custom_url": custom_url,
            "channel_id": channel_id,
            "message": f"Login confirmado na API do YouTube: {channel_title}" + (f" ({custom_url})" if custom_url else ""),
        }
    except Exception as exc:
        err_str = str(exc)
        if "invalid_grant" in err_str.lower():
            err_str = "Sessão do YouTube expirada ou revogada (invalid_grant). Clique em Conectar para logar novamente."
        return {
            "ok": False,
            "connected": False,
            "has_client_secret": secret_path.exists(),
            "channel_title": "",
            "error": err_str,
        }


def upload_to_youtube(
    video_path: Path,
    title: str,
    description: str,
    hashtags: list[str] | None = None,
    publish_at_utc: datetime | None = None,
    privacy_status: str = "public",
    category_id: str = "22",
    credentials_dir: Path | None = None,
    default_language: str = "pt-BR",
) -> dict[str, Any]:
    """
    Faz upload oficial via YouTube Data API v3.
    - Se `publish_at_utc` estiver no futuro (>2 min), usa agendamento nativo do YouTube (`publishAt`),
      publicando automaticamente mesmo com o PC desligado!
    """
    if not video_path.exists():
        raise FileNotFoundError(f"Arquivo de vídeo não encontrado: {video_path}")

    creds = _load_credentials(credentials_dir)
    if not creds or not creds.valid:
        raise RuntimeError(
            "Conta do YouTube não conectada. Abra o painel Web (aba Contas Conectadas) e clique em 'Conectar YouTube'."
        )

    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    yt_lang = (default_language or "pt-BR").strip() or "pt-BR"
    fallback_title = "Story" if yt_lang.lower().startswith("en") else ("Historia" if yt_lang.lower().startswith("es") else "História")
    clean_title = (title or fallback_title).strip()
    if "#shorts" not in clean_title.lower() and len(clean_title) <= 91:
        clean_title = f"{clean_title} #Shorts"
    clean_title = clean_title[:100]

    tags_list = [h.lstrip("#").strip() for h in (hashtags or []) if h.strip()]
    if "shorts" not in [t.lower() for t in tags_list]:
        tags_list.append("Shorts")

    hash_line = " ".join(h if h.startswith("#") else f"#{h}" for h in (hashtags or ["#Shorts"]))
    full_desc = f"{(description or clean_title).strip()}\n\n{hash_line}".strip()

    status_body: dict[str, Any] = {
        "selfDeclaredMadeForKids": False,
    }
    now_utc = datetime.now(timezone.utc)
    is_scheduled = False
    if publish_at_utc is not None:
        dt_utc = publish_at_utc.astimezone(timezone.utc)
        if (dt_utc - now_utc).total_seconds() > 120:
            # YouTube exige privacyStatus='private' quando publishAt é definido
            status_body["privacyStatus"] = "private"
            status_body["publishAt"] = dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
            is_scheduled = True
        else:
            status_body["privacyStatus"] = privacy_status
    else:
        status_body["privacyStatus"] = privacy_status

    body = {
        "snippet": {
            "title": clean_title,
            "description": full_desc[:5000],
            "tags": tags_list[:20],
            "categoryId": category_id,
            "defaultLanguage": yt_lang,
            "defaultAudioLanguage": yt_lang,
        },
        "status": status_body,
    }

    youtube = build("youtube", "v3", credentials=creds)
    media = MediaFileUpload(str(video_path), chunksize=1024 * 1024 * 4, resumable=True, mimetype="video/mp4")
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)

    response = None
    try:
        while response is None:
            _, response = request.next_chunk()
    except Exception as exc:
        if "youtubeSignupRequired" in str(exc):
            raise RuntimeError(
                "Esta conta Google ainda não tem um canal do YouTube ativo (youtubeSignupRequired). "
                "Crie o canal em https://www.youtube.com/create_channel, clique em 'Desconectar' e reconecte "
                "selecionando o canal na aba Contas Conectadas."
            ) from exc
        raise

    video_id = response.get("id", "")
    url = f"https://youtube.com/shorts/{video_id}" if video_id else ""
    return {
        "ok": True,
        "video_id": video_id,
        "url": url,
        "scheduled_natively": is_scheduled,
        "publish_at": status_body.get("publishAt", ""),
    }
