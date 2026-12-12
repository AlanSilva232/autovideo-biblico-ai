from __future__ import annotations

import csv
import json
import os
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from src.models import VideoScript
from src.visual_generator import expected_visual_path, is_valid_image_file
from src.visual_shots import expand_scenes_to_shots


@dataclass(frozen=True)
class BatchSlot:
    scheduled_at: datetime
    slot_key: str
    folder_name: str

    @property
    def scheduled_iso(self) -> str:
        return self.scheduled_at.strftime("%Y-%m-%dT%H:%M")


def parse_times(raw: str | list[str]) -> list[time]:
    """Aceita '12:00,19:00' ou lista; valida e ordena sem duplicar."""
    parts = raw.split(",") if isinstance(raw, str) else list(raw)
    parsed: list[time] = []
    for part in parts:
        text = str(part).strip()
        if not text:
            continue
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", text):
            raise ValueError(f"Horário inválido: {text!r}. Use HH:MM, ex.: 12:00,19:00")
        hour, minute = [int(v) for v in text.split(":")]
        value = time(hour=hour, minute=minute)
        if value not in parsed:
            parsed.append(value)
    if not parsed:
        raise ValueError("Informe pelo menos um horário, ex.: --times 12:00,19:00")
    return sorted(parsed)


def build_batch_slots(
    start_date: date,
    days: int = 7,
    times: str | list[str] = "12:00,19:00",
) -> list[BatchSlot]:
    """Slots determinísticos: 7 dias x 2 horários = 14 itens por padrão."""
    if days < 1 or days > 31:
        raise ValueError("--days deve ficar entre 1 e 31.")
    parsed_times = parse_times(times)
    slots: list[BatchSlot] = []
    for offset in range(days):
        day = start_date + timedelta(days=offset)
        for hhmm in parsed_times:
            scheduled = datetime.combine(day, hhmm)
            slots.append(
                BatchSlot(
                    scheduled_at=scheduled,
                    slot_key=f"{day.isoformat()}_{hhmm.strftime('%H:%M')}",
                    folder_name=f"lote_{day.strftime('%Y%m%d')}_{hhmm.strftime('%H%M')}",
                )
            )
    return slots


def build_image_queue_entries(
    slot: BatchSlot,
    script: VideoScript,
    project_dir: Path,
    output_dir: Path,
    shots_per_scene: int = 2,
) -> list[dict[str, Any]]:
    """Entradas da fila Fooocus/Colab para um vídeo, com status done/missing."""
    entries: list[dict[str, Any]] = []
    shots = expand_scenes_to_shots(script.scenes, shots_per_scene, script.character_anchor)
    for shot in shots:
        expected = expected_visual_path(project_dir, shot, shots_per_scene)
        legacy = project_dir / "visuals" / f"scene_{shot.scene_index:02d}.jpg"
        actual = expected
        if (
            shots_per_scene > 1
            and shot.shot_index == 1
            and not is_valid_image_file(expected)
            and is_valid_image_file(legacy)
        ):
            actual = legacy
        try:
            relative = actual.resolve().relative_to(output_dir.resolve()).as_posix()
        except Exception:
            relative = actual.as_posix()
        entries.append(
            {
                "slot_key": slot.slot_key,
                "scheduled_at": slot.scheduled_iso,
                "folder": slot.folder_name,
                "title": script.title,
                "topic": script.topic,
                "bible_reference": script.bible_reference,
                "scene": shot.scene_index,
                "shot": shot.shot_index,
                "prompt": shot.image_prompt,
                "output_path": relative,
                "status": "done" if is_valid_image_file(actual) else "missing",
            }
        )
    return entries


def write_image_queue(
    entries: list[dict[str, Any]],
    queue_json_path: Path,
    queue_csv_path: Path | None = None,
) -> tuple[Path, Path | None]:
    """Escreve fila JSON (+CSV) de forma atômica, para levar ao Colab/Drive."""
    queue_json_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "total": len(entries),
        "done": sum(1 for e in entries if e.get("status") == "done"),
        "missing": sum(1 for e in entries if e.get("status") != "done"),
        "entries": entries,
    }
    tmp = queue_json_path.with_suffix(queue_json_path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, queue_json_path)

    written_csv: Path | None = None
    if queue_csv_path is not None:
        queue_csv_path.parent.mkdir(parents=True, exist_ok=True)
        fieldnames = [
            "slot_key",
            "scheduled_at",
            "folder",
            "title",
            "topic",
            "bible_reference",
            "scene",
            "shot",
            "prompt",
            "output_path",
            "status",
        ]
        tmp_csv = queue_csv_path.with_suffix(queue_csv_path.suffix + ".tmp")
        with tmp_csv.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            for entry in entries:
                writer.writerow({key: entry.get(key, "") for key in fieldnames})
        os.replace(tmp_csv, queue_csv_path)
        written_csv = queue_csv_path
    return queue_json_path, written_csv
