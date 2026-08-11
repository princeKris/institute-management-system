import json
import os
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import SimpleTestCase

from tools import institute_control_panel as control_panel
from tools import run_institute_server as server_runner


class ServerCommandTests(SimpleTestCase):
    def test_development_command_uses_wrapper_mode_loopback_and_port(self):
        spec = control_panel.ServerSpec(
            mode="development",
            host="127.0.0.1",
            port=8123,
            threads=4,
        )

        command = control_panel.build_server_command(spec)

        self.assertEqual(command[0], str(control_panel.PYTHON))
        self.assertEqual(command[1], str(control_panel.SERVER_RUNNER))
        self.assertEqual(command[command.index("--mode") + 1], "development")
        self.assertEqual(command[command.index("--listen") + 1], "127.0.0.1")
        self.assertEqual(command[command.index("--port") + 1], "8123")
        self.assertEqual(command[command.index("--threads") + 1], "4")

    def test_control_panel_rejects_exposed_development_server(self):
        spec = control_panel.ServerSpec(
            mode="development",
            host="0.0.0.0",
            port=8000,
        )

        with self.assertRaisesRegex(ValueError, "restricted to 127.0.0.1"):
            control_panel.validate_server_spec(spec)

    def test_server_runner_rejects_exposed_development_server(self):
        options = SimpleNamespace(
            mode="development",
            listen="0.0.0.0",
            port=8000,
            threads=8,
            trusted_proxy=None,
        )

        with self.assertRaisesRegex(ValueError, "loopback address"):
            server_runner.validate_arguments(options)


class BackupDiscoveryTests(SimpleTestCase):
    def test_complete_v2_backup_is_usable_and_incomplete_backup_is_not(self):
        with TemporaryDirectory() as temporary:
            backup_root = Path(temporary)
            complete = backup_root / "institute_backup_20260811_120000_000001"
            incomplete = backup_root / "institute_backup_20260811_120100_000002"
            complete.mkdir()
            incomplete.mkdir()
            complete_manifest = {
                "manifest_version": 2,
                "created_at": "2026-08-11T12:00:00+05:30",
                "database_engine": "sqlite",
                "database_backup": "db.sqlite3",
                "database_integrity": "ok",
                "database_bytes": 4096,
                "database_sha256": "a" * 64,
                "database_table_count": 1,
                "database_tables": ["django_migrations"],
                "database_row_counts": {"django_migrations": 1},
                "media_directory": "media",
                "media_file_count": 0,
                "media_bytes": 0,
                "media_files": [],
            }
            (complete / "manifest.json").write_text(
                json.dumps(complete_manifest),
                encoding="utf-8",
            )
            (incomplete / "manifest.json").write_text(
                json.dumps(
                    {
                        "manifest_version": 2,
                        "created_at": "2026-08-11T12:01:00+05:30",
                        "media_bytes": 0,
                        "media_file_count": 0,
                    }
                ),
                encoding="utf-8",
            )

            records = {
                record.path.name: record
                for record in control_panel.discover_backups(backup_root)
            }

        complete_record = records[complete.name]
        self.assertTrue(complete_record.usable)
        self.assertEqual(complete_record.manifest_version, 2)
        self.assertEqual(complete_record.status, "Ready for verification")

        incomplete_record = records[incomplete.name]
        self.assertFalse(incomplete_record.usable)
        self.assertEqual(incomplete_record.manifest_version, "?")
        self.assertTrue(incomplete_record.status.startswith("Incomplete or invalid:"))


class ProductionPreflightTests(SimpleTestCase):
    def test_preflight_diagnostics_never_include_secret_contents(self):
        secret = "SUPER-SENSITIVE-DO-NOT-LOG"
        environment = {
            "INSTITUTE_ENVIRONMENT": "production",
            "INSTITUTE_DEBUG": "False",
            "INSTITUTE_SECRET_KEY": secret,
            "INSTITUTE_ALLOWED_HOSTS": "institute.example.test",
            "INSTITUTE_SECURE_SSL": "False",
            "INSTITUTE_TRUST_X_FORWARDED_PROTO": "False",
        }
        spec = control_panel.ServerSpec(mode="production", host="127.0.0.1")

        with TemporaryDirectory() as temporary:
            with patch.dict(os.environ, environment, clear=True), patch.object(
                control_panel,
                "PROJECT_ROOT",
                Path(temporary),
            ):
                issues = control_panel.production_preflight_issues(spec)

        rendered = "\n".join(issues)
        self.assertIn("INSTITUTE_SECRET_KEY", rendered)
        self.assertNotIn(secret, rendered)


class BrowserAndProbeTests(SimpleTestCase):
    def test_browser_url_targets_loopback_login(self):
        self.assertEqual(
            control_panel.browser_url(8123),
            "http://127.0.0.1:8123/accounts/login/",
        )

    def test_probe_uses_loopback_with_an_allowed_host_header(self):
        response = Mock(status=302)
        response.read.return_value = b""
        connection = Mock()
        connection.getresponse.return_value = response

        with patch.dict(
            os.environ,
            {"INSTITUTE_ALLOWED_HOSTS": "institute.example.test,localhost"},
        ), patch.object(
            control_panel.http.client,
            "HTTPConnection",
            return_value=connection,
        ) as connection_class:
            ready, status = control_panel.probe_backend(8123, timeout=0.25)

        self.assertTrue(ready)
        self.assertEqual(status, 302)
        connection_class.assert_called_once_with("127.0.0.1", 8123, timeout=0.25)
        connection.request.assert_called_once_with(
            "GET",
            "/accounts/login/",
            headers={"Host": "institute.example.test"},
        )
        response.read.assert_called_once_with(512)
        connection.close.assert_called_once_with()


class BackgroundJobTests(SimpleTestCase):
    def test_starting_job_updates_operation_string_variable(self):
        panel = control_panel.InstituteControlPanel.__new__(
            control_panel.InstituteControlPanel
        )
        panel.busy_operation = None
        panel.operation_var = Mock()
        panel.operation_label = object()
        panel.progress = Mock()
        panel._update_button_states = Mock()

        with patch.object(threading, "Thread") as thread_class:
            started = panel._run_job("Starting server", Mock())

        self.assertTrue(started)
        self.assertEqual(panel.busy_operation, "Starting server")
        panel.operation_var.set.assert_called_once_with("Starting server")
        panel.progress.start.assert_called_once_with(12)
        thread_class.return_value.start.assert_called_once_with()
