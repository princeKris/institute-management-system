import hashlib
import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connections
from django.utils import timezone


def _sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class Command(BaseCommand):
    help = "Create a consistent SQLite database backup with media and a manifest."

    def add_arguments(self, parser):
        parser.add_argument(
            "--output",
            type=Path,
            default=Path(settings.BASE_DIR) / "backups",
            help="Parent directory for the timestamped backup folder.",
        )

    def handle(self, *args, **options):
        connection = connections["default"]
        if connection.vendor != "sqlite":
            raise CommandError(
                "backup_institute currently supports SQLite only. Use your database "
                "server's native consistent-backup tooling."
            )

        output_root = options["output"].expanduser().resolve()
        media_source = Path(settings.MEDIA_ROOT).expanduser().resolve()
        try:
            output_root.relative_to(media_source)
        except ValueError:
            pass
        else:
            raise CommandError(
                "The backup output directory cannot be inside MEDIA_ROOT; "
                "that would recursively include the backup in itself."
            )
        output_root.mkdir(parents=True, exist_ok=True)
        timestamp = timezone.localtime().strftime("%Y%m%d_%H%M%S_%f")
        destination = output_root / f"institute_backup_{timestamp}"
        try:
            destination.mkdir()
        except FileExistsError as error:
            raise CommandError(f"Backup destination already exists: {destination}") from error

        database_backup = destination / "db.sqlite3"
        connection.ensure_connection()
        source_connection = connection.connection
        if not isinstance(source_connection, sqlite3.Connection):
            raise CommandError("The active SQLite connection is unavailable.")

        with closing(sqlite3.connect(database_backup)) as target_connection:
            source_connection.backup(target_connection)
            integrity = target_connection.execute("PRAGMA integrity_check").fetchone()[0]
            database_tables = [
                row[0]
                for row in target_connection.execute(
                    "SELECT name FROM sqlite_master "
                    "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
                )
            ]
            database_row_counts = {
                table: target_connection.execute(
                    f'SELECT COUNT(*) FROM "{table.replace(chr(34), chr(34) * 2)}"'
                ).fetchone()[0]
                for table in database_tables
            }
        if integrity.lower() != "ok":
            raise CommandError(f"SQLite backup integrity check failed: {integrity}")

        media_destination = destination / "media"
        if media_source.exists():
            shutil.copytree(media_source, media_destination)
        else:
            media_destination.mkdir()

        media_files = sorted(
            (path for path in media_destination.rglob("*") if path.is_file()),
            key=lambda path: path.relative_to(media_destination).as_posix(),
        )
        media_inventory = [
            {
                "path": path.relative_to(media_destination).as_posix(),
                "bytes": path.stat().st_size,
                "sha256": _sha256(path),
            }
            for path in media_files
        ]
        manifest = {
            "manifest_version": 2,
            "created_at": timezone.now().isoformat(),
            "database_engine": "sqlite",
            "database_backup": database_backup.name,
            "database_integrity": integrity,
            "database_bytes": database_backup.stat().st_size,
            "database_sha256": _sha256(database_backup),
            "database_table_count": len(database_tables),
            "database_tables": database_tables,
            "database_row_counts": database_row_counts,
            "media_directory": media_destination.name,
            "media_file_count": len(media_files),
            "media_bytes": sum(path.stat().st_size for path in media_files),
            "media_files": media_inventory,
        }
        manifest_path = destination / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

        self.stdout.write(self.style.SUCCESS(f"Backup created: {destination}"))
