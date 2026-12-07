"""Download and stage a verified LibreOffice runtime outside the Shadow bundle."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import platform
import shutil
import sys
from tempfile import TemporaryDirectory

from studio_runtime import check_cancel, find_libreoffice, managed_office_root, office_executable, run_engine


@dataclass(frozen=True)
class OfficeDownload:
    version: str
    architecture: str
    directory: str
    filename: str
    sha256: str
    size_mb: int

    @property
    def url(self) -> str:
        return f"https://downloadarchive.documentfoundation.org/libreoffice/old/{self.version}/{self.directory}/{self.filename}"


_DOWNLOADS = {
    ("win32", "x86_64"): OfficeDownload("26.2.6.2", "Windows 64-bit", "win/x86_64", "LibreOffice_26.2.6.2_Win_x86-64.msi",
                                      "788ce7d4b56460357f57552cb8cd848e8f2254f28f6e51fa61e0c65a18096373", 373),
    ("darwin", "arm64"): OfficeDownload("26.8.0.3", "Apple silicon", "mac/aarch64", "LibreOffice_26.8.0.3_MacOS_aarch64.dmg",
                                       "8858d8058da4f862f47559486814e65efc27294da67c5e4bb56b006b1ee59f89", 299),
    ("darwin", "x86_64"): OfficeDownload("26.8.0.3", "Intel Mac", "mac/x86_64", "LibreOffice_26.8.0.3_MacOS_x86-64.dmg",
                                        "2dcbce4894e01bc1ecd594658e2cbda70ff7bfcd0b310f35d38887797172d09e", 309),
}


def office_download() -> OfficeDownload | None:
    architecture = platform.machine().lower()
    if architecture in {"amd64", "x64"}:
        architecture = "x86_64"
    if architecture == "aarch64":
        architecture = "arm64"
    return _DOWNLOADS.get((sys.platform, architecture))


def office_downloads() -> tuple[OfficeDownload, ...]:
    return tuple(_DOWNLOADS.values())


def _extract(archive: Path, stage: Path, cancel_check) -> None:
    if sys.platform == "win32":
        log = archive.with_name("msi-extraction.log")
        try:
            run_engine(["msiexec.exe", "/a", str(archive), "/qn", "/norestart",
                        f"TARGETDIR={stage}", "/L*v", str(log)], timeout=900, cancel_check=cancel_check)
        except RuntimeError as exc:
            tail = log.read_bytes()[-2048:].decode(errors="replace") if log.is_file() else ""
            raise RuntimeError(f"LibreOffice extraction failed. {exc}\n{tail}") from exc
        return
    mount = archive.parent / "mounted"
    mount.mkdir()
    app = stage / "LibreOffice.app"
    try:
        run_engine(["hdiutil", "attach", str(archive), "-nobrowse", "-readonly", "-mountpoint", str(mount)],
                   timeout=180, cancel_check=cancel_check)
        run_engine(["ditto", str(mount / "LibreOffice.app"), str(app)], timeout=600, cancel_check=cancel_check)
        run_engine(["codesign", "--verify", "--deep", "--strict", str(app)], timeout=180, cancel_check=cancel_check)
    finally:
        if mount.is_mount():
            try:
                run_engine(["hdiutil", "detach", str(mount), "-quiet"], timeout=60)
            except RuntimeError:
                run_engine(["hdiutil", "detach", str(mount), "-force", "-quiet"], timeout=60)


def install_office(progress=None, cancel_check=None, *, destination: Path | None = None,
                   archive_file: Path | None = None, download_progress=None) -> Path:
    """Use an existing engine or publish a complete, working local copy."""
    from model_catalog import _download

    check_cancel(cancel_check)
    if destination is None:
        existing = find_libreoffice()
        if existing:
            return Path(existing)
        destination = managed_office_root()
    if office_executable(destination).is_file():
        return office_executable(destination)
    release = office_download()
    if release is None:
        raise RuntimeError("Install LibreOffice for your platform, then reopen Engine status.")

    destination = destination.resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".shadow-office-", dir=destination.parent) as temporary:
        work = Path(temporary)
        archive = work / release.filename
        stage = work / "runtime"
        stage.mkdir()
        if archive_file is None:
            _download(release.url, archive, sha256=release.sha256, label="LibreOffice", progress=progress,
                      cancel_check=cancel_check, download_progress=download_progress)
        else:
            from feature_files import copy_verified

            if progress:
                progress("Verifying the local LibreOffice installer…")
            copy_verified(archive_file, archive, release.sha256, cancel_check)
        if progress:
            progress("Extracting LibreOffice into Shadow’s engine folder…")
        _extract(archive, stage, cancel_check)
        executable = office_executable(stage)
        if not executable.is_file():
            raise RuntimeError("The LibreOffice package did not contain the Office engine.")
        profile = (work / "profile").as_uri()
        version = run_engine([str(executable), f"-env:UserInstallation={profile}", "--headless", "--version"],
                             timeout=90, cancel_check=cancel_check)
        if "LibreOffice" not in version:
            raise RuntimeError("LibreOffice did not pass its startup check.")
        check_cancel(cancel_check)
        try:
            stage.rename(destination)
        except OSError:
            if not office_executable(destination).is_file():
                raise
    return office_executable(destination)


def remove_managed_office() -> None:
    target = managed_office_root()
    parent = target.parent.resolve()
    resolved = target.resolve()
    if resolved.parent != parent or resolved.name != target.name or target.is_symlink():
        raise ValueError("Only Shadow’s local LibreOffice folder can be removed.")
    if office_executable(resolved).is_file():
        with TemporaryDirectory(prefix=".shadow-office-remove-", dir=parent) as temporary:
            removed = Path(temporary) / "runtime"
            resolved.rename(removed)
            shutil.rmtree(removed)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", type=Path)
    print(install_office(progress=lambda message: print(message, flush=True), destination=parser.parse_args().destination))
