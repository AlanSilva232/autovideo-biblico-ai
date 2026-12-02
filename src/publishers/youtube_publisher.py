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


def _load_credentials():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    if not TOKEN_PATH.exists():
        return None
    creds = Credentials.from_authorized_user_file(str(TOKEN_PATH), YOUTUBE_SCOPES)
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        TOKEN_PATH.write_text(creds.to_json(), encoding="utf-8")
    return creds


def get_youtube_status() -> dict[str, Any]:
    has_secret = CLIENT_SECRET_PATH.exists()
    connected = False
    channel_title = ""
    error = ""

    if TOKEN_PATH.exists():
        try:
            creds = _load_credentials()
            if creds and creds.valid:
                connected = True
                # Tenta ler o nome do canal em cache local ou via API leve
                meta_file = CREDENTIALS_DIR / "youtube_channel.json"
                if meta_file.exists():
                    channel_title = json.loads(meta_file.read_text(encoding="utf-8")).get("title", "")
        except Exception as exc:
            error = str(exc)

    return {
        "has_client_secret": has_secret,
        "connected": connected,
        "channel_title": channel_title,
        "client_secret_path": str(CLIENT_SECRET_PATH.resolve()),
        "error": error,
    }


def authorize_youtube() -> dict[str, Any]:
    """Abre o fluxo oficial OAuth2 do Google no navegador e salva o token localmente."""
    if not CLIENT_SECRET_PATH.exists():
        raise FileNotFoundError(
            f"Arquivo '{CLIENT_SECRET_PATH}' não encontrado. "
            "Baixe o JSON de credenciais OAuth (App para computador) no Google Cloud Console e salve nessa pasta."
        )

    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build

    CREDENTIALS_DIR.mkdir(parents=True, exist_ok=True)
    flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRET_PATH), YOUTUBE_SCOPES)
    # "select_account consent" obriga o Google a exibir o seletor de Conta de Marca / Canal do YouTube!
    creds = flow.run_local_server(
        port=0,
        prompt="select_account consent",
        authorization_prompt_message="Abrindo login oficial do YouTube no navegador...",
        success_message="YouTube conectado com sucesso! Você já pode fechar esta aba e voltar ao AutoVideo Bíblico AI.",
    )
    TOKEN_PATH.write_text(creds.to_json(), encoding="utf-8")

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
        if TOKEN_PATH.exists():
            TOKEN_PATH.unlink()
        extra = f" (Detalhe: {check_error[:180]})" if check_error else ""
        raise RuntimeError(
            "A conta escolhida no login não tinha o canal do YouTube vinculado (youtubeSignupRequired). "
            "Na tela do Google, após escolher seu e-mail, selecione o canal 'contosreligiosos254' (Conta de Marca) "
            f"e tente novamente.{extra}"
        )

    (CREDENTIALS_DIR / "youtube_channel.json").write_text(
        json.dumps({"title": channel_title}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return {"connected": True, "channel_title": channel_title}


def disconnect_youtube() -> None:
    for p in (TOKEN_PATH, CREDENTIALS_DIR / "youtube_channel.json"):
        if p.exists():
            p.unlink()


def upload_to_youtube(
    video_path: Path,
    title: str,
    description: str,
    hashtags: list[str] | None = None,
    publish_at_utc: datetime | None = None,
    privacy_status: str = "public",
    category_id: str = "22",  # People & Blogs (padrão amplamente usado em Shorts bíblicos)
) -> dict[str, Any]:
    """
    Faz upload oficial via YouTube Data API v3.
    - Se `publish_at_utc` estiver no futuro (>2 min), usa agendamento nativo do YouTube (`publishAt`),
      publicando automaticamente mesmo com o PC desligado!
    """
    if not video_path.exists():
        raise FileNotFoundError(f"Arquivo de vídeo não encontrado: {video_path}")

    creds = _load_credentials()
    if not creds or not creds.valid:
        raise RuntimeError(
            "Conta do YouTube não conectada. Abra o painel Web (aba Contas Conectadas) e clique em 'Conectar YouTube'."
        )

    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    clean_title = (title or "História Bíblica").strip()
    if "#shorts" not in clean_title.lower() and len(clean_title) <= 91:
        clean_title = f"{clean_title} #Shorts"
    clean_title = clean_title[:100]

    tags_list = [h.lstrip("#").strip() for h in (hashtags or []) if h.strip()]
    if "shorts" not in [t.lower() for t in tags_list]:
        tags_list.append("Shorts")

    hash_line = " ".join(h if h.startswith("#") else f"#{h}" for h in (hashtags or ["#Shorts", "#HistoriasBiblicas"]))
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
            "defaultLanguage": "pt-BR",
            "defaultAudioLanguage": "pt-BR",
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
