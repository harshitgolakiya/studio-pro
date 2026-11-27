"""Detect that the previous Shadow session ended without a clean shutdown.

A hard crash (access violation, Python fatal error) never reaches shadow.log,
so without this the user only sees the window vanish. A marker file is written
at startup and removed on a normal close; a marker left behind by a process
that no longer exists means the last session died. Windows Error Reporting
drops minidumps in %LOCALAPPDATA%\\CrashDumps when LocalDumps is enabled, so
those are located too and offered to the diagnostics bundle.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import json
import logging
import os
from pathlib import Path
import sys

from settings import get_app_data_dir

log = logging.getLogger(__name__)

MARKER_NAME = "session.running"
REPORT_NAME = "last-crash.json"
DUMP_PREFIXES = ("Shadow.exe.", "python.exe.", "pythonw.exe.")


def marker_path() -> Path:
    return get_app_data_dir() / MARKER_NAME


def report_path() -> Path:
    return get_app_data_dir() / REPORT_NAME


def crash_dump_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "CrashDumps"


@dataclass
class CrashReport:
    started_at: str
    pid: int
    version: str
    dumps: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"started_at": self.started_at, "pid": self.pid, "version": self.version, "dumps": self.dumps,
                "detected_at": datetime.now().isoformat(timespec="seconds")}


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    import ctypes

    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value == 259  # STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def recent_dumps(since: datetime | None, limit: int = 3, folder: Path | None = None) -> list[Path]:
    folder = folder or crash_dump_dir()
    if not folder.is_dir():
        return []
    found = []
    for path in folder.glob("*.dmp"):
        if not path.name.startswith(DUMP_PREFIXES):
            continue
        try:
            mtime = datetime.fromtimestamp(path.stat().st_mtime)
        except OSError:
            continue
        if since is None or mtime >= since:
            found.append((mtime, path))
    found.sort(reverse=True)
    return [p for _, p in found[:limit]]


def check_previous_session(version: str) -> CrashReport | None:
    """Return a CrashReport if the last session left its marker behind, else None.

    Must be called before mark_running() so the old marker is still visible.
    """
    path = marker_path()
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    pid = int(data.get("pid", 0) or 0)
    if pid == os.getpid():
        return None  # this very process wrote it (window re-created, tests): not a crash
    if pid and _pid_alive(pid):
        return None  # another Shadow instance is simply still running
    started = str(data.get("started_at", ""))
    try:
        since = datetime.fromisoformat(started) if started else None
    except ValueError:
        since = None
    report = CrashReport(started_at=started, pid=pid, version=str(data.get("version", "")),
                         dumps=[str(p) for p in recent_dumps(since)])
    try:
        report_path().write_text(json.dumps(report.to_dict(), indent=2), encoding="utf-8")
    except OSError:
        pass
    log.warning("previous session (pid %s, started %s) did not shut down cleanly; dumps: %s",
                pid, started or "unknown", ", ".join(report.dumps) or "none found")
    return report


def mark_running(version: str) -> None:
    try:
        marker_path().write_text(json.dumps({
            "pid": os.getpid(),
            "started_at": datetime.now().isoformat(timespec="seconds"),
            "version": version,
            "executable": sys.executable,
        }), encoding="utf-8")
    except OSError:
        log.debug("could not write session marker", exc_info=True)


def mark_clean_exit() -> None:
    try:
        path = marker_path()
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if int(data.get("pid", 0) or 0) in (0, os.getpid()):
                path.unlink()
    except (OSError, ValueError):
        pass
