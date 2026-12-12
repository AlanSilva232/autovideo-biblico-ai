from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from src.batch_queue import build_batch_slots, build_image_queue_entries, write_image_queue
from src.config import AppConfig
from src.pipeline import load_state, prepare_video_project, run_video_pipeline, update_state
from src.visual_generator import MissingVisualsError, collect_existing_visuals


ProgressCallback = Callable[[str], None]


@dataclass
class BatchItemResult:
    slot_key: str
    scheduled_at: str
    folder: str
    project_dir: Path
    topic: str
    title: str
    status: str  # ready | waiting_images | failed
    images_done: int
    images_total: int
    agenda_action: str = "not_scheduled"
    error: str = ""


@dataclass
class BatchWeekResult:
    start_date: date
    days: int
    times: list[str]
    items: list[BatchItemResult] = field(default_factory=list)
    queue_json_path: Path | None = None
    queue_csv_path: Path | None = None
    manifest_path: Path | None = None

    @property
    def ready_count(self) -> int:
        return sum(1 for item in self.items if item.status == "ready")

    @property
    def waiting_count(self) -> int:
        return sum(1 for item in self.items if item.status == "waiting_images")

    @property
    def failed_count(self) -> int:
        return sum(1 for item in self.items if item.status == "failed")


def _write_manifest(path: Path, result: BatchWeekResult) -> Path:
    payload = {
        "version": 1,
        "start_date": result.start_date.isoformat(),
        "days": result.days,
        "times": result.times,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "queue_json": result.queue_json_path.name if result.queue_json_path else None,
        "queue_csv": result.queue_csv_path.name if result.queue_csv_path else None,
        "items": [
            {
                "slot_key": item.slot_key,
                "scheduled_at": item.scheduled_at,
                "folder": item.folder,
                "topic": item.topic,
                "title": item.title,
                "status": item.status,
                "images_done": item.images_done,
                "images_total": item.images_total,
                "agenda_action": item.agenda_action,
                "error": item.error,
            }
            for item in result.items
        ],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return path


def run_batch_week(
    config: AppConfig,
    days: int = 7,
    times: str | list[str] = "12:00,19:00",
    start_date: date | None = None,
    platforms: list[str] | None = None,
    generate_missing_visuals: bool = False,
    force: bool = False,
    demo: bool = False,
    offline: bool = False,
    schedule: bool = True,
    agenda_path: Path | None = None,
    on_progress: ProgressCallback | None = None,
) -> BatchWeekResult:
    """Prepara o lote semanal retomável (padrão: 7 dias x 2 = 14 vídeos).

    Fluxo Fooocus/Colab (padrão):
    1. Cria/reaproveita roteiros em pastas determinísticas lote_YYYYMMDD_HHMM.
    2. Exporta fila de imagens JSON/CSV com prompt e caminho esperado.
    3. Só renderiza os vídeos cujas imagens já foram importadas.
    4. Associa cada pasta ao slot da agenda sem duplicar slot_key.

    Rode de novo depois de importar as imagens do Colab: roteiros, imagens,
    áudios e vídeos prontos são reaproveitados. Com
    generate_missing_visuals=True, as imagens faltantes são geradas pela
    cascata atual em vez de esperar o Fooocus.
    """

    def emit(msg: str) -> None:
        if on_progress:
            on_progress(msg)

    start = start_date or (date.today() + timedelta(days=1))
    slots = build_batch_slots(start, days=days, times=times)
    times_label = [slot.scheduled_at.strftime("%H:%M") for slot in slots[: len(slots) // max(days, 1)]] if slots else []
    # Deduplica preservando ordem (times_label acima pode repetir em dias=... ).
    seen_times: list[str] = []
    for slot in slots:
        label = slot.scheduled_at.strftime("%H:%M")
        if label not in seen_times:
            seen_times.append(label)
    times_label = seen_times

    output_dir = Path(config.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    shots_per_scene = max(1, int(config.visual_shots_per_scene or 2))
    chosen_platforms = platforms or ["youtube", "tiktok", "kwai"]

    result = BatchWeekResult(start_date=start, days=days, times=times_label)
    queue_entries: list[dict[str, Any]] = []
    reserved_topics: list[str] = []

    # Agenda só é segura se a pasta do lote estiver no output do scheduler,
    # ou se um agenda_path explícito for informado (testes/uso avançado).
    agenda_allowed = schedule
    agenda_note = ""
    if schedule and agenda_path is None:
        try:
            from src.scheduler import OUTPUT_DIR as SCHEDULER_OUTPUT_DIR

            if output_dir.resolve() != Path(SCHEDULER_OUTPUT_DIR).resolve():
                agenda_allowed = False
                agenda_note = "agenda_skipped_output_mismatch"
                emit(
                    "Aviso: OUTPUT_DIR difere do output do scheduler; "
                    "lote preparado sem associar à agenda."
                )
        except Exception:
            agenda_allowed = False
            agenda_note = "agenda_skipped_unavailable"

    for slot in slots:
        project_dir = output_dir / slot.folder_name
        emit(f"[{slot.scheduled_iso}] Preparando {slot.folder_name}...")
        try:
            script, _llm_used, _script_path = prepare_video_project(
                topic=None,
                config=config,
                project_dir=project_dir,
                demo=demo,
                offline=offline,
                force=force,
                excluded_topics=reserved_topics,
            )
            if script.topic and script.topic not in reserved_topics:
                reserved_topics.append(script.topic)

            entries = build_image_queue_entries(
                slot, script, project_dir, output_dir, shots_per_scene
            )
            queue_entries.extend(entries)
            images_done = sum(1 for e in entries if e["status"] == "done")
            images_total = len(entries)

            status = "waiting_images"
            error = ""
            if images_done == images_total or generate_missing_visuals or offline:
                try:
                    run_video_pipeline(
                        topic=script.topic,
                        config=config,
                        demo=demo,
                        offline=offline,
                        project_dir=project_dir,
                        force=force,
                        force_script=False,
                        visual_mode="cascade" if (generate_missing_visuals or offline) else "existing-only",
                        excluded_topics=reserved_topics,
                    )
                    status = "ready"
                    # Recalcula após geração/render para o manifesto ficar fiel.
                    assets, missing = collect_existing_visuals(
                        script.scenes, project_dir, config, script.character_anchor
                    )
                    images_done = len(assets)
                    images_total = len(assets) + len(missing)
                except MissingVisualsError as exc:
                    status = "waiting_images"
                    error = str(exc)
            else:
                update_state(
                    project_dir,
                    "visuals",
                    "waiting_images",
                    expected=images_total,
                    ready=images_done,
                    missing=[e["output_path"] for e in entries if e["status"] != "done"],
                )
                emit(
                    f"[{slot.scheduled_iso}] Aguardando imagens: {images_done}/{images_total} "
                    f"({script.title})"
                )

            agenda_action = agenda_note or "not_scheduled"
            if agenda_allowed:
                from src.scheduler import upsert_batch_schedule_item

                _item, agenda_action = upsert_batch_schedule_item(
                    scheduled_at=slot.scheduled_iso,
                    platforms=chosen_platforms,
                    folder=slot.folder_name,
                    slot_key=slot.slot_key,
                    topic=script.topic,
                    title=script.title,
                    description=script.description,
                    hashtags=script.hashtags,
                    bible_reference=script.bible_reference,
                    agenda_path=agenda_path,
                )

            result.items.append(
                BatchItemResult(
                    slot_key=slot.slot_key,
                    scheduled_at=slot.scheduled_iso,
                    folder=slot.folder_name,
                    project_dir=project_dir,
                    topic=script.topic,
                    title=script.title,
                    status=status,
                    images_done=images_done,
                    images_total=images_total,
                    agenda_action=agenda_action,
                    error=error,
                )
            )
            if status == "ready":
                emit(f"[{slot.scheduled_iso}] Pronto: {script.title}")
        except Exception as exc:
            # Um item com falha não derruba a semana inteira; ele fica
            # registrado e pode ser retomado rodando o lote de novo.
            emit(f"[{slot.scheduled_iso}] Falha: {exc}")
            result.items.append(
                BatchItemResult(
                    slot_key=slot.slot_key,
                    scheduled_at=slot.scheduled_iso,
                    folder=slot.folder_name,
                    project_dir=project_dir,
                    topic="",
                    title="",
                    status="failed",
                    images_done=0,
                    images_total=6 * shots_per_scene,
                    agenda_action="not_scheduled",
                    error=str(exc),
                )
            )

    # Reexporta a fila com o status final (imagens geradas nesta rodada já
    # aparecem como done na próxima leitura das pastas).
    final_entries: list[dict[str, Any]] = []
    for slot, item in zip(slots, result.items):
        if item.status == "failed" and not item.title:
            continue
        from src.pipeline import load_script_json

        script = load_script_json(item.project_dir / "script.json")
        if script is None:
            continue
        final_entries.extend(
            build_image_queue_entries(slot, script, item.project_dir, output_dir, shots_per_scene)
        )
    if final_entries:
        queue_entries = final_entries

    stamp = start.isoformat()
    queue_json = output_dir / f"lote_semanal_{stamp}_imagens.json"
    queue_csv = output_dir / f"lote_semanal_{stamp}_imagens.csv"
    result.queue_json_path, result.queue_csv_path = write_image_queue(
        queue_entries, queue_json, queue_csv
    )
    result.manifest_path = _write_manifest(
        output_dir / f"lote_semanal_{stamp}_manifest.json", result
    )
    emit(
        f"Lote {stamp}: {result.ready_count} pronto(s), "
        f"{result.waiting_count} aguardando imagens, {result.failed_count} falha(s). "
        f"Fila: {result.queue_json_path.name}"
    )
    return result
