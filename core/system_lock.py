"""Cross-process lock shared by the server and offline recovery tooling."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path


class SystemLockError(RuntimeError):
    """Raised when another server or recovery process owns the system lock."""


class SystemOperationLock:
    """Hold an advisory, non-blocking lock for one project-wide operation.

    The lock is intentionally implemented with the Python standard library so
    the production server wrapper and recovery command can share it without an
    additional dependency. The adjacent JSON file is informational only; the
    operating-system file lock is the authority.
    """

    def __init__(self, lock_path: Path, operation: str):
        self.path = Path(lock_path).expanduser().resolve()
        self.operation = operation
        self.info_path = self.path.with_name(f"{self.path.stem}.json")
        self._stream = None
        self._locked = False

    def acquire(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        stream = self.path.open("a+b")
        try:
            stream.seek(0, os.SEEK_END)
            if stream.tell() == 0:
                stream.write(b"\0")
                stream.flush()
            stream.seek(0)
            self._lock_stream(stream)
        except (OSError, BlockingIOError) as error:
            stream.close()
            owner = self.read_owner()
            detail = ""
            if owner:
                operation = owner.get("operation", "another operation")
                pid = owner.get("pid", "unknown")
                detail = f" Current owner: {operation} (PID {pid})."
            raise SystemLockError(
                "The institute server/recovery lock is already held." + detail
            ) from error

        self._stream = stream
        self._locked = True
        self._write_owner()
        return self

    def release(self):
        if not self._stream:
            return
        try:
            # Remove our informational record while the authoritative file lock
            # is still held, so a new owner cannot write metadata that this
            # process then accidentally removes.
            try:
                self.info_path.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                pass
            if self._locked:
                self._unlock_stream(self._stream)
        finally:
            self._locked = False
            self._stream.close()
            self._stream = None

    def read_owner(self):
        try:
            value = json.loads(self.info_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError, OSError, UnicodeError):
            return None
        return value if isinstance(value, dict) else None

    def _write_owner(self):
        payload = {
            "operation": self.operation,
            "pid": os.getpid(),
            "started_at": datetime.now(timezone.utc).isoformat(),
        }
        temporary = self.info_path.with_name(f".{self.info_path.name}.{os.getpid()}.tmp")
        try:
            temporary.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            os.replace(temporary, self.info_path)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass

    @staticmethod
    def _lock_stream(stream):
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            return

        import fcntl

        fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    @staticmethod
    def _unlock_stream(stream):
        stream.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            return

        import fcntl

        fcntl.flock(stream.fileno(), fcntl.LOCK_UN)

    def __enter__(self):
        return self.acquire()

    def __exit__(self, exc_type, exc_value, traceback):
        self.release()
        return False
