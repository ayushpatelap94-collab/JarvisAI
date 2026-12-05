"""V11.2 legacy-state snapshot helper.

This module does not migrate or mutate Jarvis memory. It creates a one-time
copy of the old JSON memory/history files so Phase 4A can migrate them into a
single SQLite memory store without guessing what existed before the migration.
"""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import shutil


def _file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_json_write(path: Path, data) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    with temp.open("w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.flush()
    temp.replace(path)


def prepare_legacy_snapshot(base_dir: str, project_root: str) -> str:
    """Create a one-time pre-SQLite snapshot without changing active files."""
    base = Path(base_dir)
    project = Path(project_root)
    destination = project / "data" / "memory_migration" / "v11_2_snapshot"
    destination.mkdir(parents=True, exist_ok=True)

    manifest_path = destination / "manifest.json"
    files = []

    for name in ("memory.json", "conversation_history.json"):
        source = base / name
        target = destination / name
        if not source.exists():
            continue

        if not target.exists():
            shutil.copy2(source, target)

        files.append(
            {
                "name": name,
                "sha256": _file_sha256(target),
                "size_bytes": target.stat().st_size,
            }
        )

    if not manifest_path.exists():
        _atomic_json_write(
            manifest_path,
            {
                "schema": "jarvis-legacy-memory-snapshot-v1",
                "created_at_utc": datetime.now(timezone.utc).isoformat(),
                "purpose": "Read-only source snapshot for Phase 4A SQLite memory migration",
                "files": files,
            },
        )

    return str(destination)
