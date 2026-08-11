from io import StringIO
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connections

from core.recovery import RecoveryError, perform_offline_restore, sqlite_details
from core.system_lock import SystemLockError, SystemOperationLock

from .verify_institute_backup import validate_backup


CONFIRMATION = "RESTORE LIVE DATA"


class Command(BaseCommand):
    help = (
        "Offline-only live restore from a verified version 2 institute backup. "
        "Creates and verifies a cold safety backup before staging and swapping data."
    )

    def add_arguments(self, parser):
        parser.add_argument("backup", type=Path, help="Backup directory to restore.")
        parser.add_argument(
            "--safety-output",
            type=Path,
            default=Path(settings.BASE_DIR) / "backups",
            help="Parent directory for the mandatory pre-restore safety backup.",
        )
        parser.add_argument(
            "--confirm",
            required=True,
            help=f'Exact confirmation phrase: "{CONFIRMATION}".',
        )

    def handle(self, *args, **options):
        if options["confirm"] != CONFIRMATION:
            raise CommandError(f'Type the exact confirmation phrase: "{CONFIRMATION}".')

        connection = connections["default"]
        if connection.vendor != "sqlite":
            raise CommandError("Live restore currently supports SQLite only.")

        database_target = Path(connection.settings_dict["NAME"]).expanduser().resolve()
        media_target = Path(settings.MEDIA_ROOT).expanduser().resolve()
        source = validate_backup(options["backup"])
        if source["manifest"].get("manifest_version") != 2:
            raise CommandError("Live restore requires a version 2 backup.")

        try:
            source_details = sqlite_details(source["database"])
            if source_details["integrity"].lower() != "ok":
                raise RecoveryError("Selected backup failed SQLite integrity_check.")
            if source_details["foreign_key_errors"]:
                raise RecoveryError("Selected backup contains foreign-key violations.")
            if database_target.is_file():
                live_details = sqlite_details(database_target)
                if source_details["migrations"] != live_details["migrations"]:
                    raise RecoveryError(
                        "Backup migration history differs from the installed live "
                        "database. Restore with the matching application release."
                    )
        except RecoveryError as error:
            raise CommandError(str(error)) from error

        lock_path = Path(settings.BASE_DIR) / ".institute-operation.lock"
        try:
            with SystemOperationLock(lock_path, "offline live restore"):
                safety_output = options["safety_output"].expanduser().resolve()
                try:
                    safety_output.relative_to(source["root"])
                except ValueError:
                    pass
                else:
                    raise CommandError(
                        "The safety-backup output cannot be inside the selected backup."
                    )
                safety_output.mkdir(parents=True, exist_ok=True)
                before = {
                    path.resolve()
                    for path in safety_output.iterdir()
                    if path.is_dir()
                }
                capture = StringIO()
                self.stdout.write("Creating mandatory cold safety backup of live data...")
                call_command(
                    "backup_institute",
                    output=safety_output,
                    stdout=capture,
                )
                self.stdout.write(capture.getvalue().strip())
                after = {
                    path.resolve()
                    for path in safety_output.iterdir()
                    if path.is_dir()
                }
                created = sorted(after - before)
                if len(created) != 1:
                    raise CommandError(
                        "Could not identify exactly one pre-restore safety backup."
                    )
                safety_backup = created[0]
                validate_backup(safety_backup)
                self.stdout.write(f"Safety backup verified: {safety_backup}")

                connections.close_all()
                result = perform_offline_restore(
                    source=source,
                    database_target=database_target,
                    media_target=media_target,
                    safety_backup=safety_backup,
                    operation_parent=Path(settings.BASE_DIR),
                )
        except (SystemLockError, RecoveryError) as error:
            raise CommandError(str(error)) from error

        self.stdout.write(
            self.style.SUCCESS(
                "Live data restored and verified. All restored login sessions "
                f"were invalidated ({result.cleared_sessions} session(s))."
            )
        )
        self.stdout.write(f"Recovery receipt: {result.receipt}")
        self.stdout.write(f"Pre-restore safety backup: {result.safety_backup}")
        if result.cleanup_warning:
            self.stderr.write(self.style.WARNING(result.cleanup_warning))
