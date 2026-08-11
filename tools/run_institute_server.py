"""Run the institute server while holding the shared server/recovery lock."""

from __future__ import annotations

import argparse
import ipaddress
import logging
import os
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402
from django.conf import settings  # noqa: E402
from django.core.exceptions import ImproperlyConfigured  # noqa: E402
from django.core.management import call_command  # noqa: E402
from django.core.management.base import CommandError  # noqa: E402

from core.recovery import pending_recovery_directories  # noqa: E402
from core.system_lock import SystemLockError, SystemOperationLock  # noqa: E402


LOGGER = logging.getLogger("institute.server")


def _loopback_address(value: str) -> bool:
    return value.strip().lower() in {"127.0.0.1", "localhost", "::1"}


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mode",
        choices=("production", "development"),
        default="production",
    )
    parser.add_argument("--listen", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--threads", type=int, default=8)
    parser.add_argument(
        "--trusted-proxy",
        help="Exact reverse-proxy address trusted for X-Forwarded-Proto.",
    )
    return parser


def validate_arguments(options):
    if not 1 <= options.port <= 65535:
        raise ValueError("Port must be between 1 and 65535.")
    if not 1 <= options.threads <= 64:
        raise ValueError("Threads must be between 1 and 64.")
    if options.mode == "development" and not _loopback_address(options.listen):
        raise ValueError("The development server is restricted to a loopback address.")
    if options.mode == "production" and settings.ENVIRONMENT != "production":
        raise ValueError("INSTITUTE_ENVIRONMENT must be production for Waitress mode.")
    if settings.TRUST_X_FORWARDED_PROTO and not options.trusted_proxy:
        raise ValueError(
            "INSTITUTE_TRUST_X_FORWARDED_PROTO is enabled, but no exact trusted "
            "proxy address was supplied."
        )
    if options.trusted_proxy and not settings.TRUST_X_FORWARDED_PROTO:
        raise ValueError(
            "A trusted proxy was supplied while INSTITUTE_TRUST_X_FORWARDED_PROTO "
            "is disabled."
        )
    if options.trusted_proxy:
        try:
            ipaddress.ip_address(options.trusted_proxy)
        except ValueError as error:
            raise ValueError(
                "The trusted proxy must be one exact IPv4 or IPv6 address, never a wildcard."
            ) from error


def run_preflight(mode):
    pending = pending_recovery_directories(PROJECT_ROOT)
    if pending:
        raise RuntimeError(
            "A recovery workspace requires manual review before the server can start: "
            + ", ".join(str(path) for path in pending)
        )
    LOGGER.info("Running Django system checks.")
    call_command("check", deploy=mode == "production")
    LOGGER.info("Checking for unapplied database migrations.")
    call_command("migrate", check=True, verbosity=1)
    if mode == "production":
        manifest = Path(settings.STATIC_ROOT) / "staticfiles.json"
        if not manifest.is_file():
            raise RuntimeError(
                "Collected static assets are missing. Run collectstatic before starting."
            )


def run_server(options):
    lock_path = PROJECT_ROOT / ".institute-operation.lock"
    with SystemOperationLock(lock_path, f"{options.mode} server"):
        run_preflight(options.mode)
        if options.mode == "development":
            LOGGER.warning("Starting Django's development server on loopback only.")
            call_command(
                "runserver",
                f"{options.listen}:{options.port}",
                use_reloader=False,
                verbosity=1,
            )
            return

        from waitress import serve

        from config.wsgi import application

        waitress_options = {
            "listen": f"{options.listen}:{options.port}",
            "threads": options.threads,
        }
        if options.trusted_proxy:
            waitress_options.update(
                {
                    "trusted_proxy": options.trusted_proxy,
                    "trusted_proxy_headers": {"x-forwarded-proto"},
                }
            )
        LOGGER.info(
            "Starting Waitress on %s:%s with %s threads.",
            options.listen,
            options.port,
            options.threads,
        )
        serve(application, **waitress_options)


def main(argv=None):
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        django.setup()
        options = build_parser().parse_args(argv)
        validate_arguments(options)
        run_server(options)
    except (
        CommandError,
        ImproperlyConfigured,
        SystemLockError,
        ValueError,
        RuntimeError,
    ) as error:
        LOGGER.error("%s", error)
        return 2
    except KeyboardInterrupt:
        LOGGER.info("Server interrupted.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
