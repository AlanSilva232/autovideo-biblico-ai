from __future__ import annotations

import argparse
import os
import subprocess
import sys
from datetime import date
from pathlib import Path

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
        "--profile",
        help="ID do perfil/nicho criado no painel Web (ex: biblico, terror_sombrio, autoajuda).",
    )
    parser.add_argument(
        "--source-file",
        help="Caminho de um arquivo .txt com uma história/resumo para adaptar em vídeo.",
    )
    parser.add_argument(
        "--music-mood",
        choices=["celestial", "terror", "tensao", "calmo", "epico"],
        help="Clima da trilha sonora gerada (padrão herdado do perfil).",
    )
    parser.add_argument(
        "--style",
        choices=list(VISUAL_STYLES.keys()),
        help="Estilo visual: 3d, 3d_sombrio, terror_gotico, noir, ilustracao, realista ou pintura.",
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
        choices=["auto", "fooocus", "cloudflare", "pollinations", "google", "huggingface", "pexels", "hybrid"],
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
        "--visual-shots",
        type=int,
        choices=[1, 2, 3, 4],
        help="Imagens por cena de narração (padrão: VISUAL_SHOTS_PER_SCENE ou 2 = 12 imagens).",
    )
    parser.add_argument(
        "--project-dir",
        help="Pasta determinística/reutilizável do vídeo (retomada). Sem ela, cria pasta com timestamp.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Refaz roteiro/voz/imagens/render mesmo se já existirem na pasta.",
    )
    parser.add_argument(
        "--existing-images-only",
        action="store_true",
        help="Não chama IA de imagem; usa só imagens já importadas (fluxo Fooocus/Colab).",
    )
    parser.add_argument(
        "--batch-week",
        action="store_true",
        help="Prepara o lote semanal retomável e exporta a fila de imagens para Fooocus/Colab.",
    )
    parser.add_argument("--days", type=int, default=7, help="Dias do lote semanal (padrão: 7).")
    parser.add_argument(
        "--times",
        default="12:00,19:00",
        help="Horários diários do lote, separados por vírgula (padrão: 12:00,19:00).",
    )
    parser.add_argument(
        "--start-date",
        help="Primeiro dia do lote em AAAA-MM-DD (padrão: amanhã).",
    )
    parser.add_argument(
        "--platforms",
        default="youtube,tiktok,kwai",
        help="Plataformas da agenda do lote (padrão: youtube,tiktok,kwai).",
    )
    parser.add_argument(
        "--generate-missing-visuals",
        action="store_true",
        help="No lote, gera imagens faltantes pela cascata atual em vez de esperar o Fooocus.",
    )
    parser.add_argument(
        "--no-schedule",
        action="store_true",
        help="No lote, prepara pastas/fila sem associar os slots à agenda.",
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
    if args.profile:
        from src.profiles import get_profile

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

    source_text = None
    if args.source_file:
        source_text = Path(args.source_file).read_text(encoding="utf-8")

    if args.batch_week:
        from src.batch_week import run_batch_week

        try:
            start = date.fromisoformat(args.start_date) if args.start_date else None
            platforms = [p.strip() for p in args.platforms.split(",") if p.strip()]
            batch = run_batch_week(
                config=config,
                days=args.days,
                times=args.times,
                start_date=start,
                platforms=platforms,
                generate_missing_visuals=args.generate_missing_visuals,
                force=args.force,
                demo=args.demo,
                offline=args.offline,
                schedule=not args.no_schedule,
                on_progress=lambda msg: console.print(f"[dim]{msg}[/dim]"),
            )
        except Exception as exc:
            console.print(f"[bold red]Erro no lote semanal:[/bold red] {exc}")
            return 1

        table = Table(title="Lote semanal", show_lines=False)
        table.add_column("Horário", style="cyan")
        table.add_column("Status")
        table.add_column("Imagens", justify="right")
        table.add_column("Agenda")
        table.add_column("Título")
        for item in batch.items:
            table.add_row(
                item.scheduled_at.replace("T", " "),
                item.status,
                f"{item.images_done}/{item.images_total}",
                item.agenda_action,
                item.title or item.error[:60],
            )
        console.print(table)
        console.print(
            Panel.fit(
                f"[bold green]Lote preparado:[/bold green] {batch.ready_count} pronto(s), "
                f"{batch.waiting_count} aguardando imagens, {batch.failed_count} falha(s)\n"
                f"[white]Fila Fooocus JSON:[/white] [cyan]{batch.queue_json_path}[/cyan]\n"
                f"[white]Fila Fooocus CSV:[/white] [cyan]{batch.queue_csv_path}[/cyan]\n"
                f"[white]Manifesto:[/white] [cyan]{batch.manifest_path}[/cyan]\n"
                "Depois de importar as imagens, rode o mesmo comando de novo para renderizar e agendar.",
                border_style="green",
            )
        )
        return 0 if batch.failed_count == 0 else 1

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
            f"[bold yellow]AutoVideo Bíblico AI — 6 Cenas x {config.visual_shots_per_scene} Imagens + Trilha Sonora[/bold yellow]\n"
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
            project_dir=Path(args.project_dir) if args.project_dir else None,
            force=args.force,
            visual_mode="existing-only" if args.existing_images_only else "cascade",
            source_text=source_text,
        )

        table = Table(title="Cenas da História Bíblica", show_lines=False)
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
            table.add_row(
                str(scene.index),
                f"{sa.duration:.1f}s" if sa else "-",
                providers,
                preview,
            )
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
