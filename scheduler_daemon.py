from __future__ import annotations

import time

from rich.console import Console
from rich.panel import Panel

from src.scheduler import SchedulerEngine, get_autopilot_config, save_autopilot_config


console = Console()


def main() -> None:
    cfg = get_autopilot_config()
    if not cfg.get("enabled"):
        cfg = save_autopilot_config({"enabled": True})

    console.print(
        Panel.fit(
            f"[bold yellow]AutoVideo Bíblico AI — Piloto Automático Ativo[/bold yellow]\n"
            f"[cyan]Horários diários:[/cyan] {', '.join(cfg.get('daily_times') or [])}\n"
            f"[cyan]Plataformas:[/cyan] {', '.join(cfg.get('platforms') or [])}\n"
            f"[cyan]Estilo:[/cyan] {cfg.get('style')} | [cyan]Antecedência de geração:[/cyan] {cfg.get('lead_minutes')} min\n"
            f"[dim]Mantenha esta janela minimizada. Os vídeos serão gerados e postados automaticamente![/dim]",
            border_style="yellow",
        )
    )

    engine = SchedulerEngine(
        on_log=lambda msg: console.print(f"[dim][{time.strftime('%H:%M:%S')}][/dim] {msg}"),
        poll_seconds=20,
    )
    engine.start()

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        console.print("\n[yellow]Piloto automático pausado.[/yellow]")
        engine.stop()


if __name__ == "__main__":
    main()
