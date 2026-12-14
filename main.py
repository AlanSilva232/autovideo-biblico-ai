from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from src.config import AppConfig
from src.pipeline import run_video_pipeline
from src.profiles import get_profile
from src.script_generator import pick_next_topic
from src.styles import VISUAL_STYLES, get_visual_style


console = Console()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="AutoVideo AI Studio — Gerador automático de vídeos verticais 9:16 (Multi-Nicho)."
    )
    parser.add_argument("topic", nargs="?", help="Tema ou história (ou deixe vazio para sortear).")
    parser.add_argument("--profile", help="ID do perfil/nicho (ex: biblico, contos_sombrios).")
    parser.add_argument("--source-file", help="Arquivo .txt com uma história/resumo para adaptar em vídeo.")
    parser.add_argument("--style", choices=list(VISUAL_STYLES.keys()), help="Estilo visual.")
    parser.add_argument(
        "--music-mood",
        choices=["celestial", "terror", "tensao", "calmo", "epico"],
        help="Clima da trilha sonora gerada.",
    )
    parser.add_argument("--random", action="store_true", help="Sorteia automaticamente um tema inédito.")
    parser.add_argument(
        "--llm",
        choices=["auto", "gemini", "cloudflare", "groq", "pollinations"],
        help="Provedor de IA de roteiro.",
    )
    parser.add_argument(
        "--visual",
        choices=["auto", "fooocus", "cloudflare", "pollinations", "google", "huggingface", "pexels", "hybrid"],
        help="IA principal de imagens (com failover automático).",
    )
    parser.add_argument("--voice", help="Voz do Edge-TTS (ex: pt-BR-AntonioNeural).")
    parser.add_argument("--duration", type=int, help="Duração alvo aproximada em segundos (padrão: 72s).")
    parser.add_argument("--visual-shots", type=int, choices=[1, 2, 3, 4], help="Imagens por cena (padrão: 2 = 12 imgs).")
    parser.add_argument("--no-music", action="store_true", help="Desativa a trilha sonora de fundo.")
    parser.add_argument("--project-dir", help="Pasta reutilizável do vídeo (retomada).")
    parser.add_argument("--force", action="store_true", help="Refaz etapas mesmo se já existirem na pasta.")
    parser.add_argument("--existing-images-only", action="store_true", help="Usa só imagens já salvas na pasta.")
    parser.add_argument("--open", action="store_true", help="Abre a pasta do vídeo no Windows Explorer ao terminar.")
    parser.add_argument("--demo", action="store_true", help="Roteiro de demonstração sem chamar LLM.")
    parser.add_argument("--offline", action="store_true", help="Modo de teste técnico sem internet.")
    return parser.parse_args()


def _reveal_in_explorer(video_path: str) -> None:
    if os.name == "nt":
        try:
            subprocess.Popen(["explorer", f"/select,{video_path}"])
        except Exception:
            pass


def main() -> int:
    args = parse_args()
    config = AppConfig.from_env()
    if args.profile:
        get_profile(args.profile).apply_to_config(config)

    if args.llm:
        config.llm_provider = args.llm
    if args.visual:
        config.visual_provider = args.visual
    if args.style:
        config.visual_style = args.style
    if args.music_mood:
        config.music_mood = args.music_mood
    if args.voice:
        config.tts_voice = args.voice
    if args.duration:
        config.target_duration_seconds = args.duration
    if args.no_music:
        config.music_enabled = False
    if args.visual_shots:
        config.visual_shots_per_scene = args.visual_shots

    source_text = Path(args.source_file).read_text(encoding="utf-8") if args.source_file else None
    style_preset = get_visual_style(config.visual_style)
    active_cascade = config.resolve_visual_cascade()
    history_path = config.output_dir / "historico.json"

    topic = (args.topic or "").strip()
    if not topic and not source_text:
        if args.random:
            topic = pick_next_topic(history_path, config=config)
        elif args.demo or args.offline:
            topic = "Benaia enfrentando um leão dentro de uma cova em um dia de neve (2 Samuel 23:20)"
        else:
            console.print("[bold yellow]Digite o tema/história (ou Enter para sortear):[/bold yellow]")
            topic = input("> ").strip() or pick_next_topic(history_path, config=config)

    console.print(
        Panel.fit(
            f"[bold yellow]AutoVideo AI Studio — 6 Cenas x {config.visual_shots_per_scene} Imagens[/bold yellow]\n"
            f"[cyan]Perfil:[/cyan] {config.profile_id} ({config.niche_key}) | "
            f"[cyan]Estilo:[/cyan] {style_preset.key} | [cyan]Trilha:[/cyan] {config.music_mood}\n"
            f"[cyan]Tema:[/cyan] {topic or '(Resumo de arquivo)'}\n"
            f"[cyan]Cascata visual:[/cyan] {' → '.join(active_cascade)}",
            border_style="yellow",
        )
    )

    try:
        result = run_video_pipeline(
            topic=topic or None,
            config=config,
            demo=args.demo,
            offline=args.offline,
            on_progress=lambda pct, msg: console.print(f"[dim][{pct:3d}%][/dim] {msg}"),
            project_dir=Path(args.project_dir) if args.project_dir else None,
            force=args.force,
            visual_mode="existing-only" if args.existing_images_only else "cascade",
            source_text=source_text,
        )

        table = Table(title="Cenas Geradas", show_lines=False)
        table.add_column("#", justify="center", style="cyan")
        table.add_column("Duração", justify="right")
        table.add_column("Visual", style="magenta")
        table.add_column("Narração")
        audios_by_scene = {sa.scene_index: sa for sa in result.scene_audios}
        assets_by_scene: dict[int, list] = {}
        for asset in result.scene_assets:
            assets_by_scene.setdefault(asset.scene_index, []).append(asset)
        for scene in result.script.scenes:
            sa = audios_by_scene.get(scene.index)
            providers = ", ".join(
                f"shot {a.shot_index}:{a.provider}" for a in assets_by_scene.get(scene.index, [])
            )
            preview = scene.narration if len(scene.narration) <= 68 else scene.narration[:65] + "..."
            table.add_row(str(scene.index), f"{sa.duration:.1f}s" if sa else "-", providers, preview)
        console.print(table)

        console.print(
            Panel.fit(
                f"[bold green]Vídeo gerado com sucesso![/bold green]\n"
                f"[white]Título:[/white] [yellow]{result.script.title}[/yellow]\n"
                f"[white]Duração final:[/white] [cyan]~{result.duration_seconds:.1f}s[/cyan]\n"
                f"[white]MP4 final:[/white] [cyan]{result.video_path.resolve()}[/cyan]\n"
                f"[white]Hashtags:[/white] {' '.join(result.script.hashtags)}",
                border_style="green",
            )
        )

        if args.open:
            _reveal_in_explorer(str(result.video_path.resolve()))
        return 0
    except Exception as exc:
        console.print(f"[bold red]Erro no pipeline:[/bold red] {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
