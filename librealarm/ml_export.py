from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

from .paths import APP_DIR
from .storage import ReadingStore

STEP_MINUTES = 5


def _local_naive(value: datetime) -> datetime:
    if value.tzinfo is not None:
        return value.astimezone().replace(tzinfo=None)
    return value


def _nearest_five_minutes(value: datetime) -> datetime:
    value = _local_naive(value).replace(second=0, microsecond=0)
    remainder = value.minute % STEP_MINUTES
    if remainder >= STEP_MINUTES / 2:
        value += timedelta(minutes=STEP_MINUTES - remainder)
    else:
        value -= timedelta(minutes=remainder)
    return value


def export_glupredkit_csv(output_path: Path, *, include_events: bool = False) -> dict[str, int | str]:
    """Export local readings to GluPredKit's 5-minute CSV convention.

    Event features are opt-in because treating an unlogged meal or insulin
    event as zero would silently create incorrect training labels.
    """
    store = ReadingStore()
    readings = store.all_readings()
    if not readings:
        raise ValueError("В локальной базе пока нет показаний CGM.")

    cgm_by_bin: dict[datetime, list[float]] = defaultdict(list)
    for reading in readings:
        cgm_by_bin[_nearest_five_minutes(reading.timestamp)].append(reading.value_mg_dl)

    event_by_bin: dict[datetime, dict[str, float]] = defaultdict(
        lambda: {"carbs": 0.0, "bread_units": 0.0, "insulin": 0.0}
    )
    event_count = 0
    if include_events:
        for event in store.all_events():
            key = _nearest_five_minutes(event.occurred_at)
            values = event_by_bin[key]
            if event.carbohydrates_g is not None:
                values["carbs"] += event.carbohydrates_g
                event_count += 1
            if event.bread_units is not None:
                values["bread_units"] += event.bread_units
                event_count += 1
            if event.insulin_units is not None:
                values["insulin"] += event.insulin_units
                event_count += 1

    first = min(cgm_by_bin)
    last = max(cgm_by_bin)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fields = ["datetime", "CGM", "hour", "day_of_week"]
    if include_events:
        fields.extend(("carbs", "bread_units", "insulin"))

    missing_count = 0
    row_count = 0
    with output_path.open("w", encoding="utf-8-sig", newline="") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=fields)
        writer.writeheader()
        cursor = first
        while cursor <= last:
            values = cgm_by_bin.get(cursor, [])
            if not values:
                missing_count += 1
            row: dict[str, object] = {
                "datetime": cursor.isoformat(sep=" "),
                "CGM": f"{sum(values) / len(values):.3f}" if values else "",
                "hour": cursor.hour,
                "day_of_week": cursor.weekday(),
            }
            if include_events:
                event_values = event_by_bin.get(
                    cursor,
                    {"carbs": 0.0, "bread_units": 0.0, "insulin": 0.0},
                )
                row.update(
                    {
                        name: f"{event_values[name]:.3f}"
                        for name in ("carbs", "bread_units", "insulin")
                    }
                )
            writer.writerow(row)
            row_count += 1
            cursor += timedelta(minutes=STEP_MINUTES)

    return {
        "output": str(output_path),
        "readings": len(readings),
        "rows": row_count,
        "missing_cgm_bins": missing_count,
        "event_values": event_count,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Экспортируйте локальные показания LibreAlarm для GluPredKit."
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=APP_DIR / "ml" / "glupredkit" / "librealarm.csv",
        help="Путь к CSV. По умолчанию файл создаётся в %LOCALAPPDATA%/LibreAlarm.",
    )
    parser.add_argument(
        "--include-events",
        action="store_true",
        help="Добавить carbs/bread_units/insulin. Используйте только если журнал событий полный.",
    )
    args = parser.parse_args()
    result = export_glupredkit_csv(args.output, include_events=args.include_events)
    print(f"CSV: {result['output']}")
    print(f"Показаний в базе: {result['readings']}; строк 5-минутной сетки: {result['rows']}")
    print(f"Пустых интервалов CGM: {result['missing_cgm_bins']}")
    if args.include_events:
        print(f"Записанных числовых значений событий: {result['event_values']}")
        print("Проверьте полноту журнала: пустые интервалы событий трактуются как нулевые значения.")


if __name__ == "__main__":
    main()
