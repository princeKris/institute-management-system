"""Offline, staged recovery helpers for SQLite and protected media."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


RESTORE_PREFIX = ".institute-restore-"
SQLITE_SIDECAR_SUFFIXES = ("-journal", "-wal", "-shm")


class RecoveryError(RuntimeError):
    """Raised when an offline recovery cannot complete or roll back safely."""


@dataclass(frozen=True)
class RecoveryResult:
    operation_id: str
    source_backup: Path
    safety_backup: Path
    database_sha256: str
    cleared_sessions: int
    receipt: Path
    cleanup_warning: str = ""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def atomic_write_json(path: Path, payload: dict):
    path = Path(path)
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        with temporary.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def sqlite_details(path: Path) -> dict:
    path = Path(path).expanduser().resolve()
    try:
        database = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
        with database:
            integrity = database.execute("PRAGMA integrity_check").fetchone()[0]
            foreign_key_errors = database.execute("PRAGMA foreign_key_check").fetchall()
            tables = {
                row[0]
                for row in database.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            migrations = set()
            if "django_migrations" in tables:
                migrations = {
                    (row[0], row[1])
                    for row in database.execute(
                        "SELECT app, name FROM django_migrations ORDER BY app, name"
                    )
                }
    except sqlite3.Error as error:
        raise RecoveryError(f"SQLite validation failed for {path}: {error}") from error
    finally:
        try:
            database.close()
        except UnboundLocalError:
            pass
    return {
        "integrity": str(integrity),
        "foreign_key_errors": foreign_key_errors,
        "tables": tables,
        "migrations": migrations,
    }


def media_inventory(directory: Path) -> list[dict]:
    directory = Path(directory).expanduser().resolve()
    inventory = []
    if not directory.exists():
        return inventory
    for path in directory.rglob("*"):
        is_junction = getattr(path, "is_junction", lambda: False)()
        if path.is_symlink() or is_junction:
            raise RecoveryError(f"Media contains a link or junction: {path}")
        if path.is_file():
            inventory.append(
                {
                    "path": path.relative_to(directory).as_posix(),
                    "bytes": path.stat().st_size,
                    "sha256": sha256_file(path),
                }
            )
    return sorted(inventory, key=lambda item: item["path"])


def pending_recovery_directories(parent: Path) -> list[Path]:
    parent = Path(parent).expanduser().resolve()
    if not parent.is_dir():
        return []
    return sorted(
        (
            path
            for path in parent.iterdir()
            if path.is_dir() and path.name.startswith(RESTORE_PREFIX)
        ),
        key=lambda path: path.name,
    )


def _validate_database(path: Path, expected_hash: str | None = None):
    if expected_hash and sha256_file(path) != expected_hash:
        raise RecoveryError("The staged/restored database checksum changed unexpectedly.")
    details = sqlite_details(path)
    if details["integrity"].lower() != "ok":
        raise RecoveryError(
            f"The staged/restored database failed integrity_check: {details['integrity']}"
        )
    if details["foreign_key_errors"]:
        raise RecoveryError(
            "The staged/restored database contains foreign-key violations."
        )
    return details


def _clear_sessions(path: Path) -> int:
    try:
        with closing(sqlite3.connect(path)) as database:
            with database:
                has_sessions = database.execute(
                    "SELECT 1 FROM sqlite_master "
                    "WHERE type='table' AND name='django_session'"
                ).fetchone()
                if not has_sessions:
                    return 0
                count = database.execute(
                    "SELECT COUNT(*) FROM django_session"
                ).fetchone()[0]
                database.execute("DELETE FROM django_session")
                return count
    except sqlite3.Error as error:
        raise RecoveryError(f"Could not invalidate restored login sessions: {error}") from error


def _phase(journal: Path, payload: dict, phase: str, phase_hook=None):
    payload["phase"] = phase
    payload["updated_at"] = datetime.now(timezone.utc).isoformat()
    atomic_write_json(journal, payload)
    if phase_hook:
        phase_hook(phase)


def _same_device(first: Path, second: Path) -> bool:
    return os.stat(first).st_dev == os.stat(second).st_dev


def perform_offline_restore(
    *,
    source: dict,
    database_target: Path,
    media_target: Path,
    safety_backup: Path,
    operation_parent: Path,
    phase_hook=None,
) -> RecoveryResult:
    """Stage, swap, verify, and roll back an offline live-data restore.

    The caller must already hold the shared system-operation lock and must have
    created and verified ``safety_backup``. This function never launches or
    stops a web server.
    """

    database_target = Path(database_target).expanduser().resolve()
    media_target = Path(media_target).expanduser().resolve()
    safety_backup = Path(safety_backup).expanduser().resolve()
    operation_parent = Path(operation_parent).expanduser().resolve()
    source_root = Path(source["root"]).expanduser().resolve()
    source_database = Path(source["database"]).expanduser().resolve()
    source_media = Path(source["media"]).expanduser().resolve()
    manifest = source["manifest"]

    if manifest.get("manifest_version") != 2:
        raise RecoveryError("Live restore requires a complete version 2 backup manifest.")
    if source_database == database_target:
        raise RecoveryError("The selected backup database cannot be the live database.")
    try:
        source_root.relative_to(media_target)
    except ValueError:
        pass
    else:
        raise RecoveryError("The selected backup cannot be stored inside live media.")
    if not database_target.parent.is_dir():
        raise RecoveryError(f"Database parent does not exist: {database_target.parent}")
    media_target.parent.mkdir(parents=True, exist_ok=True)
    operation_parent.mkdir(parents=True, exist_ok=True)
    if pending_recovery_directories(operation_parent):
        raise RecoveryError(
            "An earlier recovery workspace is still present. Review it before another restore."
        )
    if not _same_device(operation_parent, database_target.parent) or not _same_device(
        operation_parent, media_target.parent
    ):
        raise RecoveryError(
            "The database, media, and recovery workspace must be on the same volume."
        )
    for suffix in SQLITE_SIDECAR_SUFFIXES:
        sidecar = Path(f"{database_target}{suffix}")
        if sidecar.exists():
            raise RecoveryError(
                f"SQLite sidecar exists; confirm every server is stopped: {sidecar}"
            )

    source_inventory = media_inventory(source_media)
    if source_inventory != source["media_inventory"]:
        raise RecoveryError("The selected backup media changed after validation.")
    _validate_database(source_database, manifest.get("database_sha256"))

    needed = manifest.get("database_bytes", 0) + manifest.get("media_bytes", 0)
    margin = max(50 * 1024 * 1024, int(needed * 0.10))
    if shutil.disk_usage(operation_parent).free < needed + margin:
        raise RecoveryError(
            "Insufficient free space to stage the restore with a safety margin."
        )

    operation_id = uuid4().hex
    operation = operation_parent / f"{RESTORE_PREFIX}{operation_id}"
    stage = operation / "staged"
    rollback = operation / "rollback"
    failed = operation / "failed-replacement"
    operation.mkdir(mode=0o700)
    stage.mkdir()
    rollback.mkdir()
    journal = operation / "journal.json"
    payload = {
        "operation_id": operation_id,
        "source_backup": str(source_root),
        "safety_backup": str(safety_backup),
        "database_target": str(database_target),
        "media_target": str(media_target),
        "started_at": datetime.now(timezone.utc).isoformat(),
    }
    _phase(journal, payload, "PREPARING", phase_hook)

    staged_database = stage / database_target.name
    staged_media = stage / "media"
    rollback_database = rollback / database_target.name
    rollback_media = rollback / "media"
    old_database_exists = database_target.is_file()
    old_media_exists = media_target.is_dir()
    old_database_hash = sha256_file(database_target) if old_database_exists else None
    old_media_inventory = media_inventory(media_target) if old_media_exists else []

    old_database_moved = False
    old_media_moved = False
    new_database_installed = False
    new_media_installed = False
    committed = False
    receipt = None

    try:
        shutil.copy2(source_database, staged_database)
        shutil.copytree(source_media, staged_media)
        _validate_database(staged_database, manifest.get("database_sha256"))
        if media_inventory(staged_media) != source_inventory:
            raise RecoveryError("The staged media copy does not match the selected backup.")
        cleared_sessions = _clear_sessions(staged_database)
        _validate_database(staged_database)
        staged_database_hash = sha256_file(staged_database)
        staged_media_inventory = media_inventory(staged_media)
        payload["cleared_sessions"] = cleared_sessions
        payload["staged_database_sha256"] = staged_database_hash
        _phase(journal, payload, "STAGED_VERIFIED", phase_hook)
        _phase(journal, payload, "SAFETY_BACKUP_VERIFIED", phase_hook)

        if old_database_exists:
            os.replace(database_target, rollback_database)
            old_database_moved = True
        _phase(journal, payload, "OLD_DB_MOVED", phase_hook)

        if old_media_exists:
            os.replace(media_target, rollback_media)
            old_media_moved = True
        _phase(journal, payload, "OLD_MEDIA_MOVED", phase_hook)

        os.replace(staged_database, database_target)
        new_database_installed = True
        _phase(journal, payload, "NEW_DB_INSTALLED", phase_hook)

        os.replace(staged_media, media_target)
        new_media_installed = True
        _phase(journal, payload, "NEW_MEDIA_INSTALLED", phase_hook)

        _validate_database(database_target, staged_database_hash)
        if media_inventory(media_target) != staged_media_inventory:
            raise RecoveryError("Installed media does not match the staged restore.")
        _phase(journal, payload, "RESTORED_PAYLOAD_VERIFIED", phase_hook)

        receipt = safety_backup / f"live_restore_receipt_{operation_id}.json"
        receipt_payload = {
            **payload,
            "phase": "COMMITTED",
            "committed_at": datetime.now(timezone.utc).isoformat(),
            "installed_database_sha256": staged_database_hash,
            "installed_media_file_count": len(staged_media_inventory),
            "note": "Restored Django login sessions were invalidated.",
        }
        atomic_write_json(receipt, receipt_payload)
        _phase(journal, payload, "COMMITTED", phase_hook)
        committed = True
    except Exception as error:
        if receipt is not None:
            try:
                receipt.unlink()
            except FileNotFoundError:
                pass
        rollback_errors = []
        try:
            failed.mkdir(exist_ok=True)
            if new_media_installed and media_target.exists():
                os.replace(media_target, failed / "media")
            if old_media_moved and rollback_media.exists():
                os.replace(rollback_media, media_target)
            elif not old_media_exists and media_target.exists():
                rollback_errors.append("unexpected live media remained")

            if new_database_installed and database_target.exists():
                os.replace(database_target, failed / database_target.name)
            if old_database_moved and rollback_database.exists():
                os.replace(rollback_database, database_target)
            elif not old_database_exists and database_target.exists():
                rollback_errors.append("unexpected live database remained")

            if old_database_exists:
                if not database_target.is_file() or sha256_file(database_target) != old_database_hash:
                    rollback_errors.append("original database validation failed")
            elif database_target.exists():
                rollback_errors.append("database target should have been absent")
            if old_media_exists:
                if not media_target.is_dir() or media_inventory(media_target) != old_media_inventory:
                    rollback_errors.append("original media validation failed")
            elif media_target.exists():
                rollback_errors.append("media target should have been absent")
        except Exception as rollback_error:
            rollback_errors.append(str(rollback_error))

        payload["failure"] = str(error)
        if rollback_errors:
            payload["rollback_errors"] = rollback_errors
            try:
                _phase(journal, payload, "ROLLBACK_FAILED")
            except OSError:
                pass
            raise RecoveryError(
                "Live restore failed and automatic rollback could not be fully "
                f"validated. Keep the server stopped. Recovery workspace: {operation}. "
                f"Details: {'; '.join(rollback_errors)}"
            ) from error

        try:
            _phase(journal, payload, "ROLLED_BACK")
        except OSError:
            pass
        raise RecoveryError(
            "Live restore failed; the original live data was restored and the "
            f"recovery workspace was retained at {operation}. Cause: {error}"
        ) from error

    cleanup_warning = ""
    if committed:
        try:
            shutil.rmtree(operation)
        except OSError as error:
            cleanup_warning = (
                f"Restore succeeded, but recovery workspace cleanup failed: {error}"
            )
    return RecoveryResult(
        operation_id=operation_id,
        source_backup=source_root,
        safety_backup=safety_backup,
        database_sha256=staged_database_hash,
        cleared_sessions=cleared_sessions,
        receipt=receipt,
        cleanup_warning=cleanup_warning,
    )
