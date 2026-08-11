import hashlib
import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


def _sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _contained_path(root, value, label):
    if not isinstance(value, str) or not value.strip():
        raise CommandError(f"Backup manifest has an invalid {label} value.")
    candidate = (root / value).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as error:
        raise CommandError(f"Backup manifest {label} escapes the backup directory.") from error
    return candidate


def _media_inventory(media_directory):
    inventory = []
    for path in media_directory.rglob("*"):
        if path.is_symlink():
            raise CommandError(f"Backup media contains a symbolic link: {path}")
        if path.is_file():
            inventory.append(
                {
                    "path": path.relative_to(media_directory).as_posix(),
                    "bytes": path.stat().st_size,
                    "sha256": _sha256(path),
                }
            )
    return sorted(inventory, key=lambda entry: entry["path"])


def validate_backup(backup_directory):
    root = backup_directory.expanduser().resolve()
    if not root.is_dir():
        raise CommandError(f"Backup directory does not exist: {root}")

    manifest_path = root / "manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise CommandError(f"Backup manifest is missing: {manifest_path}") from error
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise CommandError(f"Backup manifest is invalid: {error}") from error
    if not isinstance(manifest, dict):
        raise CommandError("Backup manifest must contain a JSON object.")
    manifest_version = manifest.get("manifest_version", 1)
    if manifest_version not in {1, 2}:
        raise CommandError(f"Unsupported backup manifest version: {manifest_version}")
    if manifest_version == 2:
        required_v2_fields = {
            "database_sha256",
            "database_table_count",
            "database_tables",
            "database_row_counts",
            "media_files",
        }
        missing = sorted(required_v2_fields.difference(manifest))
        if missing:
            raise CommandError(
                "Version 2 backup manifest is missing required fields: " + ", ".join(missing)
            )
    if manifest.get("database_engine") != "sqlite":
        raise CommandError("Only SQLite institute backups can be verified by this command.")

    database_path = _contained_path(
        root, manifest.get("database_backup"), "database_backup"
    )
    media_directory = _contained_path(
        root, manifest.get("media_directory"), "media_directory"
    )
    if not database_path.is_file():
        raise CommandError(f"Backup database is missing: {database_path}")
    if not media_directory.is_dir():
        raise CommandError(f"Backup media directory is missing: {media_directory}")

    expected_database_bytes = manifest.get("database_bytes")
    if expected_database_bytes != database_path.stat().st_size:
        raise CommandError("Backup database size does not match the manifest.")
    expected_database_hash = manifest.get("database_sha256")
    if expected_database_hash and expected_database_hash != _sha256(database_path):
        raise CommandError("Backup database checksum does not match the manifest.")

    try:
        with closing(sqlite3.connect(f"{database_path.as_uri()}?mode=ro", uri=True)) as database:
            integrity = database.execute("PRAGMA integrity_check").fetchone()[0]
            tables = [
                row[0]
                for row in database.execute(
                    "SELECT name FROM sqlite_master "
                    "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
                )
            ]
            row_counts = {
                table: database.execute(
                    f'SELECT COUNT(*) FROM "{table.replace(chr(34), chr(34) * 2)}"'
                ).fetchone()[0]
                for table in tables
            }
    except sqlite3.Error as error:
        raise CommandError(f"Backup database cannot be opened: {error}") from error
    if str(integrity).lower() != "ok":
        raise CommandError(f"Backup database integrity check failed: {integrity}")
    expected_tables = manifest.get("database_tables")
    if expected_tables is not None and expected_tables != tables:
        raise CommandError("Backup database tables do not match the manifest.")
    expected_table_count = manifest.get("database_table_count")
    if expected_table_count is not None and expected_table_count != len(tables):
        raise CommandError("Backup database table count does not match the manifest.")
    expected_row_counts = manifest.get("database_row_counts")
    if expected_row_counts is not None and expected_row_counts != row_counts:
        raise CommandError("Backup database row counts do not match the manifest.")

    inventory = _media_inventory(media_directory)
    if manifest.get("media_file_count") != len(inventory):
        raise CommandError("Backup media file count does not match the manifest.")
    if manifest.get("media_bytes") != sum(item["bytes"] for item in inventory):
        raise CommandError("Backup media byte count does not match the manifest.")
    expected_inventory = manifest.get("media_files")
    if expected_inventory is not None and expected_inventory != inventory:
        raise CommandError("Backup media inventory or checksum does not match the manifest.")

    return {
        "root": root,
        "manifest": manifest,
        "database": database_path,
        "media": media_directory,
        "tables": tables,
        "row_counts": row_counts,
        "media_inventory": inventory,
    }


class Command(BaseCommand):
    help = (
        "Verify an institute backup by copying it to an isolated restore-drill "
        "directory; this never replaces the live database or media."
    )

    def add_arguments(self, parser):
        parser.add_argument("backup", type=Path, help="Timestamped backup directory to test.")
        parser.add_argument(
            "--restore-to",
            type=Path,
            help=(
                "Keep the verified restore drill at this new path. The path must "
                "not already exist. If omitted, a temporary drill is removed after verification."
            ),
        )

    def handle(self, *args, **options):
        source = validate_backup(options["backup"])
        restore_to = options.get("restore_to")
        if source["manifest"].get("manifest_version", 1) < 2:
            self.stderr.write(
                self.style.WARNING(
                    "This legacy backup has no complete checksum inventory; "
                    "create a version 2 backup as soon as practical."
                )
            )

        if restore_to is None:
            with TemporaryDirectory(prefix="institute_restore_drill_") as temporary:
                drill = Path(temporary) / "restored_backup"
                self._copy_and_verify(source["root"], drill)
            self.stdout.write(
                self.style.SUCCESS(
                    "Backup verified through an isolated temporary restore drill; "
                    "the temporary copy was removed."
                )
            )
            return

        drill = restore_to.expanduser().resolve()
        if drill.exists():
            raise CommandError(
                f"Restore-drill destination already exists and will not be overwritten: {drill}"
            )
        try:
            drill.relative_to(source["root"])
        except ValueError:
            pass
        else:
            raise CommandError("Restore-drill destination cannot be inside the backup directory.")

        media_root = Path(settings.MEDIA_ROOT).expanduser().resolve()
        try:
            drill.relative_to(media_root)
        except ValueError:
            pass
        else:
            raise CommandError(
                "Restore-drill destination cannot be inside the live media directory."
            )

        self._copy_and_verify(source["root"], drill)
        self.stdout.write(self.style.SUCCESS(f"Backup restored and verified at: {drill}"))

    @staticmethod
    def _copy_and_verify(source, drill):
        drill.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source, drill)
        validate_backup(drill)
