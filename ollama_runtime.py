"""Install an optional Ollama runtime and manage Shadow's local-only server."""
from __future__ import annotations

import atexit
import logging
from pathlib import Path
import os
import platform
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import zipfile

from studio_runtime import check_cancel


_log = logging.getLogger(__name__)
_VERSION = "v0.40.21"
_MAC = ("ollama-darwin.tgz", "f6eb3742fafa6ed9bfe337ddcb8047a4fc369bb75f4eb4097761624e19c012ac", 191_122_583)
_PACKAGES = {
    ("win32", "x86_64"): ("ollama-windows-amd64.zip", "fa72024c5efea1161a595d09838e045f2a100feb8ab0c01f4d5b3c9d92c64130", 1_742_541_101),
    ("win32", "arm64"): ("ollama-windows-arm64.zip", "6cd6e85c7a18a6d18bd16e0396bb920c8edadbdeda35b8cb021b8c4eb05a5d66", 463_099_856),
    ("darwin", "x86_64"): _MAC,
    ("darwin", "arm64"): _MAC,
}
_lock = threading.RLock()
_servers = {}


def runtime_package():
    machine = platform.machine().lower()
    machine = {"amd64": "x86_64", "x64": "x86_64", "aarch64": "arm64"}.get(machine, machine)
    return _PACKAGES.get((sys.platform, machine))


def _runtime_root() -> Path:
    from settings import get_app_data_dir
    return get_app_data_dir() / "engines" / "ollama" / _VERSION


def _binary(root: Path) -> Path:
    return root / ("ollama.exe" if sys.platform == "win32" else "ollama")


def find_runtime() -> Path | None:
    candidates = [_binary(_runtime_root())]
    if sys.platform == "win32" and os.environ.get("LOCALAPPDATA"):
        candidates.append(_binary(Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Ollama"))
    if sys.platform == "darwin":
        candidates += [root / "Ollama.app" / "Contents" / "Resources" / "ollama"
                       for root in (Path("/Applications"), Path.home() / "Applications")]
    executable = shutil.which("ollama")
    if executable:
        candidates.append(Path(executable))
    return next((path for path in candidates if path.is_file()), None)


def _extract_runtime(archive: Path, target: Path, cancel_check=None) -> None:
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as package:
            for item in package.infolist():
                check_cancel(cancel_check)
                destination = (target / item.filename).resolve()
                if not destination.is_relative_to(target.resolve()):
                    raise ValueError("The Ollama package contains an invalid path.")
                package.extract(item, target)
    else:
        with tarfile.open(archive, "r:gz") as package:
            for item in package:
                check_cancel(cancel_check)
                package.extract(item, target, filter="data")


def install_runtime(progress=None, cancel_check=None, *, download_progress=None) -> Path:
    from model_catalog import _download

    target = _runtime_root().resolve()
    if _binary(target).is_file():
        return _binary(target)
    package = runtime_package()
    if package is None:
        raise RuntimeError("The optional Ollama runtime is unavailable for this platform.")
    name, sha256, _ = package
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".ollama-setup-", dir=target.parent) as directory:
        working = Path(directory)
        archive = working / name
        _download(f"https://github.com/ollama/ollama/releases/download/{_VERSION}/{name}", archive,
                  sha256=sha256, label="Ollama runtime", progress=progress, cancel_check=cancel_check,
                  download_progress=download_progress)
        stage = working / "runtime"
        stage.mkdir()
        if progress:
            progress("Extracting the verified Ollama runtime…")
        _extract_runtime(archive, stage, cancel_check)
        if not _binary(stage).is_file():
            raise RuntimeError("The downloaded Ollama runtime did not contain its executable.")
        check_cancel(cancel_check)
        try:
            stage.rename(target)
        except OSError:
            if not _binary(target).is_file():
                raise
    return _binary(target)


def connection_port(default: int) -> int:
    server = _servers.get(None)
    return server[1] if server and server[0].poll() is None else default


def stop_runtime(models_directory: Path | None = None) -> None:
    with _lock:
        server = _servers.pop(models_directory, None)
        if server is None or server[0].poll() is not None:
            return
        process, _ = server
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], creationflags=subprocess.CREATE_NO_WINDOW,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False, timeout=10)
        else:
            os.killpg(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()


@atexit.register
def _stop_all() -> None:
    for directory in list(_servers):
        stop_runtime(directory)


def start_runtime(executable: Path, cancel_check=None, *, models_directory: Path | None = None) -> int:
    from local_ai_text import OllamaError, _require_local_mode

    with _lock:
        check_cancel(cancel_check)
        server = _servers.get(models_directory)
        if server and server[0].poll() is None:
            _require_local_mode(cancel_check, port=server[1])
            return server[1]
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        env = dict(os.environ, OLLAMA_HOST=f"127.0.0.1:{port}", OLLAMA_NO_CLOUD="1", OLLAMA_NOPRUNE="1")
        if models_directory is not None:
            env["OLLAMA_MODELS"] = str(models_directory)
        with tempfile.TemporaryFile() as log:
            process = subprocess.Popen([str(executable), "serve"], env=env, cwd=executable.parent,
                                       stdout=log, stderr=subprocess.STDOUT,
                                       creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
                                       start_new_session=sys.platform != "win32")
            _servers[models_directory] = (process, port)
            try:
                deadline = time.monotonic() + 25
                while time.monotonic() < deadline and process.poll() is None:
                    check_cancel(cancel_check)
                    try:
                        _require_local_mode(cancel_check, timeout=1, port=port)
                        return port
                    except OllamaError:
                        time.sleep(0.2)
                log.seek(0, os.SEEK_END)
                log.seek(max(0, log.tell() - 8000))
                output = log.read().decode(errors="replace")
                _log.debug("Ollama startup output:\n%s", output.rstrip())
                errors = [line.removeprefix("Error:").strip() for line in output.splitlines() if line.startswith("Error:")]
                detail = errors[-1] if errors else "The local runtime did not become ready."
                raise RuntimeError(f"Shadow could not start the local Ollama runtime. {detail}")
            except Exception:
                stop_runtime(models_directory)
                raise


def setup_text_ai(progress=None, cancel_check=None) -> list[str]:
    from local_ai_text import DEFAULT_MODEL, OllamaError, list_local_models, pull_model
    from settings import update_setting

    try:
        models = list_local_models(cancel_check, start_enabled=False)
    except OllamaError:
        executable = find_runtime() or install_runtime(progress, cancel_check)
        if progress:
            progress("Starting Local AI on this computer…")
        try:
            start_runtime(executable, cancel_check)
        except RuntimeError:
            if executable.resolve() == _binary(_runtime_root()).resolve() or runtime_package() is None:
                raise
            executable = install_runtime(progress, cancel_check)
            start_runtime(executable, cancel_check)
        models = list_local_models(cancel_check, start_enabled=False)
    if not models:
        pull_model(DEFAULT_MODEL, progress, cancel_check)
        models = list_local_models(cancel_check, start_enabled=False)
        if DEFAULT_MODEL not in models:
            raise RuntimeError("The starter model could not be loaded after downloading.")
    if not update_setting("local_ai_enabled", True):
        raise RuntimeError("Local AI is ready for this session, but Shadow could not save its setup preference.")
    return models
