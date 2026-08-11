import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from django.test import SimpleTestCase

from .recovery import (
    RESTORE_PREFIX,
    RecoveryError,
    media_inventory,
    perform_offline_restore,
    sha256_file,
    sqlite_details,
)
from .system_lock import SystemLockError, SystemOperationLock


class SystemOperationLockTests(SimpleTestCase):
    def test_lock_records_owner_refuses_contention_and_can_be_reacquired(self):
        with TemporaryDirectory() as temporary:
            lock_path = Path(temporary) / "institute-operation.lock"
            owner_path = lock_path.with_name(f"{lock_path.stem}.json")
            first = SystemOperationLock(lock_path, "first operation")

            first.acquire()
            try:
                owner = json.loads(owner_path.read_text(encoding="utf-8"))
                self.assertEqual(owner["operation"], "first operation")
                self.assertEqual(owner["pid"], os.getpid())

                with self.assertRaises(SystemLockError) as raised:
                    SystemOperationLock(lock_path, "competing operation").acquire()
                self.assertIn("already held", str(raised.exception))
                self.assertIn("first operation", str(raised.exception))
            finally:
                first.release()

            self.assertFalse(owner_path.exists())
            with SystemOperationLock(lock_path, "later operation"):
                owner = json.loads(owner_path.read_text(encoding="utf-8"))
                self.assertEqual(owner["operation"], "later operation")
            self.assertFalse(owner_path.exists())


class OfflineRecoveryTests(SimpleTestCase):
    @staticmethod
    def _create_database(
        path,
        *,
        marker,
        sessions=0,
        migrations=(),
        foreign_key_violation=False,
    ):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as database:
            with database:
                database.execute("CREATE TABLE marker (value TEXT NOT NULL)")
                database.execute(
                    "INSERT INTO marker (value) VALUES (?)", (marker,)
                )
                database.execute(
                    "CREATE TABLE django_session ("
                    "session_key TEXT PRIMARY KEY, "
                    "session_data TEXT NOT NULL, "
                    "expire_date TEXT NOT NULL"
                    ")"
                )
                database.executemany(
                    "INSERT INTO django_session "
                    "(session_key, session_data, expire_date) VALUES (?, ?, ?)",
                    [
                        (f"session-{index}", "encoded", "2099-01-01T00:00:00Z")
                        for index in range(sessions)
                    ],
                )
                database.execute(
                    "CREATE TABLE django_migrations ("
                    "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                    "app TEXT NOT NULL, "
                    "name TEXT NOT NULL, "
                    "applied TEXT NOT NULL"
                    ")"
                )
                database.executemany(
                    "INSERT INTO django_migrations (app, name, applied) "
                    "VALUES (?, ?, ?)",
                    [
                        (app, name, "2026-08-11T00:00:00Z")
                        for app, name in migrations
                    ],
                )
                if foreign_key_violation:
                    database.execute("CREATE TABLE parent (id INTEGER PRIMARY KEY)")
                    database.execute(
                        "CREATE TABLE child ("
                        "id INTEGER PRIMARY KEY, "
                        "parent_id INTEGER REFERENCES parent(id)"
                        ")"
                    )
                    database.execute(
                        "INSERT INTO child (id, parent_id) VALUES (1, 999)"
                    )

    @staticmethod
    def _database_state(path):
        with closing(sqlite3.connect(path)) as database:
            marker = database.execute("SELECT value FROM marker").fetchone()[0]
            sessions = database.execute("SELECT COUNT(*) FROM django_session").fetchone()[0]
        return marker, sessions

    def _restore_fixture(self, root):
        root = Path(root)
        live = root / "live"
        database_target = live / "db.sqlite3"
        media_target = live / "media"
        source_root = root / "source-backup"
        source_database = source_root / "db.sqlite3"
        source_media = source_root / "media"
        safety_backup = root / "safety-backup"
        operation_parent = root / "recovery-operations"

        live.mkdir()
        media_target.mkdir()
        source_media.mkdir(parents=True)
        safety_backup.mkdir()
        operation_parent.mkdir()

        migrations = (("core", "0001_initial"), ("students", "0001_initial"))
        self._create_database(
            database_target,
            marker="old database",
            sessions=1,
            migrations=migrations,
        )
        self._create_database(
            source_database,
            marker="restored database",
            sessions=2,
            migrations=migrations,
        )
        (media_target / "old-photo.txt").write_text("old media", encoding="utf-8")
        (source_media / "new-photo.txt").write_text("restored media", encoding="utf-8")

        inventory = media_inventory(source_media)
        manifest = {
            "manifest_version": 2,
            "database_bytes": source_database.stat().st_size,
            "database_sha256": sha256_file(source_database),
            "media_bytes": sum(item["bytes"] for item in inventory),
        }
        source = {
            "root": source_root,
            "database": source_database,
            "media": source_media,
            "manifest": manifest,
            "media_inventory": inventory,
        }
        return {
            "source": source,
            "database_target": database_target,
            "media_target": media_target,
            "safety_backup": safety_backup,
            "operation_parent": operation_parent,
        }

    def test_success_replaces_live_data_clears_sessions_writes_receipt_and_cleans_up(self):
        with TemporaryDirectory() as temporary:
            fixture = self._restore_fixture(temporary)

            result = perform_offline_restore(**fixture)

            self.assertEqual(
                self._database_state(fixture["database_target"]),
                ("restored database", 0),
            )
            self.assertFalse((fixture["media_target"] / "old-photo.txt").exists())
            self.assertEqual(
                (fixture["media_target"] / "new-photo.txt").read_text(encoding="utf-8"),
                "restored media",
            )
            self.assertEqual(result.cleared_sessions, 2)
            self.assertEqual(result.database_sha256, sha256_file(fixture["database_target"]))
            self.assertEqual(result.safety_backup, fixture["safety_backup"].resolve())
            self.assertEqual(result.cleanup_warning, "")

            self.assertTrue(result.receipt.is_file())
            receipt = json.loads(result.receipt.read_text(encoding="utf-8"))
            self.assertEqual(receipt["phase"], "COMMITTED")
            self.assertEqual(receipt["operation_id"], result.operation_id)
            self.assertEqual(receipt["cleared_sessions"], 2)
            self.assertEqual(
                receipt["installed_database_sha256"],
                sha256_file(fixture["database_target"]),
            )
            self.assertIn("sessions were invalidated", receipt["note"])
            self.assertEqual(list(fixture["operation_parent"].iterdir()), [])

    def test_failure_after_new_database_install_rolls_back_and_keeps_journal(self):
        with TemporaryDirectory() as temporary:
            fixture = self._restore_fixture(temporary)

            def fail_after_database_install(phase):
                if phase == "NEW_DB_INSTALLED":
                    raise RuntimeError("injected failure after database install")

            with self.assertRaises(RecoveryError) as raised:
                perform_offline_restore(
                    **fixture,
                    phase_hook=fail_after_database_install,
                )

            self.assertIn("original live data was restored", str(raised.exception))
            self.assertEqual(
                self._database_state(fixture["database_target"]),
                ("old database", 1),
            )
            self.assertEqual(
                (fixture["media_target"] / "old-photo.txt").read_text(encoding="utf-8"),
                "old media",
            )
            self.assertFalse((fixture["media_target"] / "new-photo.txt").exists())

            workspaces = list(
                fixture["operation_parent"].glob(f"{RESTORE_PREFIX}*")
            )
            self.assertEqual(len(workspaces), 1)
            workspace = workspaces[0]
            journal = json.loads(
                (workspace / "journal.json").read_text(encoding="utf-8")
            )
            self.assertEqual(journal["phase"], "ROLLED_BACK")
            self.assertIn("injected failure", journal["failure"])
            failed_database = workspace / "failed-replacement" / "db.sqlite3"
            self.assertTrue(failed_database.is_file())
            self.assertEqual(
                self._database_state(failed_database),
                ("restored database", 0),
            )
            self.assertTrue((workspace / "staged" / "media" / "new-photo.txt").is_file())
            self.assertEqual(
                list(fixture["safety_backup"].glob("live_restore_receipt_*.json")),
                [],
            )

    def test_sqlite_details_reports_migrations_and_foreign_key_problems(self):
        with TemporaryDirectory() as temporary:
            database_path = Path(temporary) / "details.sqlite3"
            expected_migrations = {
                ("core", "0001_initial"),
                ("students", "0001_initial"),
            }
            self._create_database(
                database_path,
                marker="details",
                migrations=sorted(expected_migrations),
                foreign_key_violation=True,
            )

            details = sqlite_details(database_path)

            self.assertEqual(details["integrity"].lower(), "ok")
            self.assertEqual(details["migrations"], expected_migrations)
            self.assertTrue(
                {"marker", "django_session", "django_migrations", "parent", "child"}
                <= details["tables"]
            )
            self.assertTrue(details["foreign_key_errors"])
            self.assertEqual(details["foreign_key_errors"][0][0], "child")

    def test_pending_recovery_workspace_refuses_new_restore_without_touching_live_data(self):
        with TemporaryDirectory() as temporary:
            fixture = self._restore_fixture(temporary)
            stale = fixture["operation_parent"] / f"{RESTORE_PREFIX}stale"
            stale.mkdir()
            (stale / "journal.json").write_text(
                '{"phase": "ROLLED_BACK"}\n',
                encoding="utf-8",
            )

            with self.assertRaisesMessage(
                RecoveryError,
                "An earlier recovery workspace is still present",
            ):
                perform_offline_restore(**fixture)

            self.assertEqual(
                self._database_state(fixture["database_target"]),
                ("old database", 1),
            )
            self.assertEqual(
                (fixture["media_target"] / "old-photo.txt").read_text(encoding="utf-8"),
                "old media",
            )
            self.assertTrue(stale.is_dir())
            self.assertEqual(
                list(fixture["safety_backup"].glob("live_restore_receipt_*.json")),
                [],
            )
