from __future__ import annotations

from pathlib import Path
from typing import Any


KWAI_STUDIO_URL = "https://studio.kwai.com/"


def prepare_kwai_package(
    video_path: Path,
    title: str,
    description: str,
    hashtags: list[str] | None = None,
) -> dict[str, Any]:
    """
    O Kwai não disponibiliza API pública aberta de upload para contas independentes.
    Esta função cria automaticamente um pacote pronto na pasta do vídeo (`kwai_pronto.txt`)
    com a legenda e hashtags formatadas para colar em 1 clique no Kwai Studio / app.
    """
    if not video_path.exists():
        raise FileNotFoundError(f"Vídeo não encontrado: {video_path}")

    hash_str = " ".join(
        h if h.startswith("#") else f"#{h}"
        for h in (hashtags or ["#historiasbiblicas", "#biblia", "#fe", "#kwai"])
    )
    if "#kwai" not in hash_str.lower():
        hash_str = f"{hash_str} #kwai"

    caption = f"{title.strip()}\n\n{description.strip()}\n\n{hash_str}".strip()
    out_file = video_path.parent / "kwai_pronto.txt"
    out_file.write_text(caption, encoding="utf-8")

    return {
        "ok": True,
        "manual_ready": True,
        "package_file": str(out_file.resolve()),
        "caption": caption,
        "studio_url": KWAI_STUDIO_URL,
        "message": "Pacote Kwai pronto! Use o botão 'Copiar legenda + Kwai' no painel para postar em 10 segundos.",
    }
