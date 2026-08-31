from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo


class JobStatusStore:
    """Write the latest per-day job state without taking DuckDB's process lock."""

    def __init__(self, directory: Path, *, timezone: str) -> None:
        self.directory = directory
        self.timezone = ZoneInfo(timezone)

    def write(
        self,
        *,
        run_id: str,
        job_name: str,
        status: str,
        started_at: datetime,
        finished_at: datetime,
        message: str | None = None,
        error: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> Path:
        run_day = started_at.astimezone(self.timezone).date()
        output_dir = self.directory / run_day.isoformat()
        output_dir.mkdir(parents=True, exist_ok=True)
        output_path = output_dir / f"{job_name}.json"
        temporary_path = output_path.with_suffix(".tmp")
        temporary_path.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "run_id": run_id,
                    "job_name": job_name,
                    "status": status,
                    "started_at": started_at.isoformat(),
                    "finished_at": finished_at.isoformat(),
                    "message": message,
                    "error": error,
                    "metadata": metadata or {},
                },
                ensure_ascii=False,
                indent=2,
                default=str,
            ),
            encoding="utf-8",
        )
        temporary_path.replace(output_path)
        return output_path
