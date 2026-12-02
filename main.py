from __future__ import annotations

import argparse
import os
import subprocess
import sys

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from src.config import AppConfig
from src.pipeline import run_video_pipeline
from src.script_generator import pick_next_biblical_topic
from src.styles import VISUAL_STYLES, get_visual_style


console = Console()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Gerador 100% automático de Histórias Bíblicas em vídeo vertical (Shorts/Reels/TikTok)."
    )
    parser.add_argument(
        "topic",
        nargs="?",
        help="História ou passagem bíblica (ex: 'Davi e o gigante Golias', 'Moisés abrindo o Mar Vermelho').",
    )
    parser.add_argument(
        "--style",
        choices=list(VISUAL_STYLES.keys()),
        help="Estilo visual: ilustracao (padrão estilo Gemini), realista, 3d ou pintura.",
    )
    parser.add_argument(
        "--random",
        action="store_true",
        help="Sorteia automaticamente uma história bíblica inédita (sem repetir as já geradas).",
    )
    parser.add_argument(
        "--llm",
        choices=["auto", "gemini", "cloudflare", "groq", "pollinations"],
        help="Força o provedor de IA de roteiro.",
    )
    parser.add_argument(
        "--visual",
        choices=["auto", "cloudflare", "pollinations", "google", "huggingface", "pexels", "hybrid"],
        help="Força a IA principal de imagens (com failover automático para as demais configuradas).",
    )
    parser.add_argument(
        "--voice",
        help="Voz do Edge-TTS (ex: pt-BR-AntonioNeural ou pt-BR-FranciscaNeural).",
    )
    parser.add_argument(
        "--duration",
        type=int,
        help="Duração alvo aproximada em segundos (padrão: 72s).",
    )
    parser.add_argument(
        "--no-music",
        action="store_true",
        help="Desativa a trilha sonora instrumental de fundo.",
    )
    parser.add_argument(
        "--open",
        action="store_true",
        help="Abre a pasta do vídeo gerado no Windows Explorer ao terminar.",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Usa a história pronta em 6 cenas com narração, trilha e imagens reais por IA.",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Modo de teste técnico sem internet (apenas para depuração).",
    )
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

    if args.llm:
        config.llm_provider = args.llm
    if args.visual:
        config.visual_provider = args.visual
    if args.style:
        config.visual_style = args.style
    if args.voice:
        config.tts_voice = args.voice
    if args.duration:
        config.target_duration_seconds = args.duration
    if args.no_music:
        config.music_enabled = False

    style_preset = get_visual_style(config.visual_style)
    active_cascade = config.resolve_visual_cascade()
    history_path = config.output_dir / "historico.json"

    topic = (args.topic or "").strip()
    if not topic:
        if args.random:
            topic = pick_next_biblical_topic(history_path, config=config)
        elif args.demo or args.offline:
            topic = "Benaia enfrentando um leão dentro de uma cova em um dia de neve (2 Samuel 23:20)"
        else:
            console.print(
                "[bold yellow]Digite a história bíblica (ou pressione Enter para sortear uma inédita):[/bold yellow]"
            )
            topic = input("> ").strip() or pick_next_biblical_topic(history_path, config=config)

    console.print(
        Panel.fit(
            f"[bold yellow]AutoVideo Bíblico AI — 6 Cenas + Trilha Sonora[/bold yellow]\n"
            f"[cyan]História:[/cyan] {topic}\n"
            f"[cyan]Estilo visual:[/cyan] {style_preset.key} ({style_preset.label})\n"
            f"[cyan]Duração alvo:[/cyan] ~{config.target_duration_seconds}s | "
            f"[cyan]Trilha sonora:[/cyan] {'Sim' if config.music_enabled else 'Não'}\n"
            f"[cyan]Cascata de imagens:[/cyan] {' → '.join(active_cascade)}",
            border_style="yellow",
        )
    )

    try:
        result = run_video_pipeline(
            topic=topic,
            config=config,
            demo=args.demo,
            offline=args.offline,
            on_progress=lambda pct, msg: console.print(f"[dim][{pct:3d}%][/dim] {msg}"),
        )

        table = Table(title="Cenas da História Bíblica", show_lines=False)
        table.add_column("#", justify="center", style="cyan")
        table.add_column("Duração", justify="right")
        table.add_column("Visual", style="magenta")
        table.add_column("Narração")
        for scene, sa, asset in zip(result.script.scenes, result.scene_audios, result.scene_assets):
            preview = scene.narration if len(scene.narration) <= 68 else scene.narration[:65] + "..."
            table.add_row(str(scene.index), f"{sa.duration:.1f}s", asset.provider, preview)
        console.print(table)

        console.print(
            Panel.fit(
                f"[bold green]Vídeo bíblico gerado com sucesso![/bold green]\n"
                f"[white]Passagem:[/white] [yellow]{result.script.bible_reference or result.script.title}[/yellow]\n"
                f"[white]Duração final:[/white] [cyan]~{result.duration_seconds:.1f}s[/cyan]\n"
                f"[white]MP4 final:[/white] [cyan]{result.video_path.resolve()}[/cyan]\n"
                f"[white]Legendas SRT:[/white] [cyan]{result.srt_path.resolve()}[/cyan]\n"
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
