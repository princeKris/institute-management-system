import json
import sqlite3
from io import StringIO
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from django.core.management import CommandError, call_command
from django.test import TransactionTestCase, override_settings

from .models import Branch


class BackupCommandTests(TransactionTestCase):
    def test_backup_contains_consistent_database_media_and_manifest(self):
        Branch.objects.create(branch_code="MAIN", branch_name="Main Centre")
        with TemporaryDirectory() as output_directory, TemporaryDirectory() as media_directory:
            media_file = Path(media_directory) / "students" / "photos" / "profile.txt"
            media_file.parent.mkdir(parents=True)
            media_file.write_text("profile", encoding="utf-8")

            with override_settings(MEDIA_ROOT=media_directory):
                call_command("backup_institute", output=Path(output_directory), verbosity=0)

            backups = list(Path(output_directory).iterdir())
            self.assertEqual(len(backups), 1)
            backup = backups[0]
            with closing(sqlite3.connect(backup / "db.sqlite3")) as database:
                branch_count = database.execute("SELECT COUNT(*) FROM core_branch").fetchone()[0]
                integrity = database.execute("PRAGMA integrity_check").fetchone()[0]
            manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))

            self.assertEqual(branch_count, 1)
            self.assertEqual(integrity, "ok")
            self.assertEqual(
                (backup / "media" / "students" / "photos" / "profile.txt").read_text(
                    encoding="utf-8"
                ),
                "profile",
            )
            self.assertEqual(manifest["database_integrity"], "ok")
            self.assertEqual(manifest["manifest_version"], 2)
            self.assertEqual(len(manifest["database_sha256"]), 64)
            self.assertIn("core_branch", manifest["database_tables"])
            self.assertEqual(manifest["database_row_counts"]["core_branch"], 1)
            self.assertEqual(manifest["media_file_count"], 1)
            self.assertEqual(
                manifest["media_files"][0]["path"],
                "students/photos/profile.txt",
            )

    @mock.patch("core.management.commands.backup_institute.connections")
    def test_non_sqlite_database_is_refused(self, mocked_connections):
        mocked_connections.__getitem__.return_value.vendor = "postgresql"
        with TemporaryDirectory() as output_directory:
            with self.assertRaisesMessage(CommandError, "supports SQLite only"):
                call_command("backup_institute", output=Path(output_directory), verbosity=0)

    def test_verify_command_performs_temporary_restore_drill(self):
        Branch.objects.create(branch_code="MAIN", branch_name="Main Centre")
        with TemporaryDirectory() as output_directory, TemporaryDirectory() as media_directory:
            with override_settings(MEDIA_ROOT=media_directory):
                call_command("backup_institute", output=Path(output_directory), verbosity=0)
            backup = next(Path(output_directory).iterdir())
            stdout = StringIO()

            call_command("verify_institute_backup", backup, stdout=stdout)

            self.assertIn("isolated temporary restore drill", stdout.getvalue())

    def test_verify_command_can_keep_restore_drill_without_touching_live_database(self):
        Branch.objects.create(branch_code="MAIN", branch_name="Main Centre")
        with TemporaryDirectory() as output_directory, TemporaryDirectory() as media_directory:
            media_file = Path(media_directory) / "students" / "photo.txt"
            media_file.parent.mkdir(parents=True)
            media_file.write_text("photo", encoding="utf-8")
            with override_settings(MEDIA_ROOT=media_directory):
                call_command("backup_institute", output=Path(output_directory), verbosity=0)
            backup = next(Path(output_directory).iterdir())
            drill = Path(output_directory) / "kept_restore_drill"

            call_command("verify_institute_backup", backup, restore_to=drill, verbosity=0)

            self.assertTrue((drill / "db.sqlite3").is_file())
            self.assertEqual((drill / "media" / "students" / "photo.txt").read_text(), "photo")
            with closing(sqlite3.connect(drill / "db.sqlite3")) as database:
                branch_count = database.execute("SELECT COUNT(*) FROM core_branch").fetchone()[0]
            self.assertEqual(branch_count, 1)
            self.assertEqual(Branch.objects.count(), 1)

    def test_verify_command_rejects_tampered_media(self):
        with TemporaryDirectory() as output_directory, TemporaryDirectory() as media_directory:
            media_file = Path(media_directory) / "photo.txt"
            media_file.write_text("original", encoding="utf-8")
            with override_settings(MEDIA_ROOT=media_directory):
                call_command("backup_institute", output=Path(output_directory), verbosity=0)
            backup = next(Path(output_directory).iterdir())
            (backup / "media" / "photo.txt").write_text("tampered", encoding="utf-8")

            with self.assertRaisesMessage(CommandError, "media inventory or checksum"):
                call_command("verify_institute_backup", backup, verbosity=0)

    def test_verify_command_rejects_tampered_database(self):
        with TemporaryDirectory() as output_directory, TemporaryDirectory() as media_directory:
            with override_settings(MEDIA_ROOT=media_directory):
                call_command("backup_institute", output=Path(output_directory), verbosity=0)
            backup = next(Path(output_directory).iterdir())
            database_path = backup / "db.sqlite3"
            contents = bytearray(database_path.read_bytes())
            contents[-1] ^= 1
            database_path.write_bytes(contents)

            with self.assertRaisesMessage(CommandError, "database checksum"):
                call_command("verify_institute_backup", backup, verbosity=0)

    def test_verify_command_rejects_manifest_path_escape(self):
        with TemporaryDirectory() as output_directory, TemporaryDirectory() as media_directory:
            with override_settings(MEDIA_ROOT=media_directory):
                call_command("backup_institute", output=Path(output_directory), verbosity=0)
            backup = next(Path(output_directory).iterdir())
            manifest_path = backup / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["database_backup"] = "../db.sqlite3"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

            with self.assertRaisesMessage(CommandError, "escapes the backup directory"):
                call_command("verify_institute_backup", backup, verbosity=0)

    def test_verify_command_refuses_existing_restore_destination(self):
        with TemporaryDirectory() as output_directory, TemporaryDirectory() as media_directory:
            with override_settings(MEDIA_ROOT=media_directory):
                call_command("backup_institute", output=Path(output_directory), verbosity=0)
            backup = next(Path(output_directory).iterdir())
            existing = Path(output_directory) / "existing"
            existing.mkdir()

            with self.assertRaisesMessage(CommandError, "will not be overwritten"):
                call_command(
                    "verify_institute_backup",
                    backup,
                    restore_to=existing,
                    verbosity=0,
                )

    def test_verify_command_refuses_restore_drill_inside_live_media(self):
        with TemporaryDirectory() as output_directory, TemporaryDirectory() as media_directory:
            with override_settings(MEDIA_ROOT=media_directory):
                call_command(
                    "backup_institute",
                    output=Path(output_directory),
                    verbosity=0,
                )
                backup = next(Path(output_directory).iterdir())
                with self.assertRaisesMessage(
                    CommandError,
                    "inside the live media directory",
                ):
                    call_command(
                        "verify_institute_backup",
                        backup,
                        restore_to=Path(media_directory) / "restore-drill",
                        verbosity=0,
                    )

    def test_backup_output_cannot_be_inside_media_root(self):
        with TemporaryDirectory() as media_directory:
            with override_settings(MEDIA_ROOT=media_directory):
                with self.assertRaisesMessage(CommandError, "inside MEDIA_ROOT"):
                    call_command(
                        "backup_institute",
                        output=Path(media_directory) / "backups",
                        verbosity=0,
                    )
