"""Transfer catalog downloads without an internet connection at install time."""
from __future__ import annotations

import hashlib
from pathlib import Path

from model_catalog import ModelEntry, _download, catalog, entry_path, is_installed
from office_pack import OfficeDownload, install_office, office_download, office_downloads
from studio_runtime import StagedOutput, check_cancel, model_directories


def transferable(entry: ModelEntry) -> bool:
    return len(entry.files) == 1 and len(entry.sha256) == 64 and not (entry.repo or entry.archive or entry.bundle_archive)


def _fingerprint(source: Path, *, destination=None, cancel_check=None) -> str:
    digest = hashlib.sha256()
    check_cancel(cancel_check)
    with source.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            check_cancel(cancel_check)
            digest.update(chunk)
            if destination is not None:
                destination.write(chunk)
    check_cancel(cancel_check)
    return digest.hexdigest()


def copy_verified(source: Path, destination: Path, sha256: str, cancel_check=None) -> None:
    """Copy a file into a staging path and verify the bytes actually copied."""
    with destination.open("wb") as stream:
        if _fingerprint(source, destination=stream, cancel_check=cancel_check) != sha256.lower():
            raise ValueError(f"{source.name} does not match the verified feature download.")


def save_feature_file(entry: ModelEntry, destination: Path, *, office: OfficeDownload | None = None,
                      progress=None, cancel_check=None) -> Path:
    if not transferable(entry):
        raise ValueError("This feature does not have a verified single-file download.")
    if office is not None and (entry.kind != "office" or office not in office_downloads()):
        raise ValueError("Choose a listed Office download for your destination computer.")
    url, filename = entry.files[0]
    sha256 = entry.sha256
    if office is not None:
        url, filename, sha256 = office.url, office.filename, office.sha256
    if not destination.suffix:
        destination = destination.with_suffix(Path(filename).suffix)
    local = entry_path(entry) / filename if entry.kind != "office" and is_installed(entry) else None
    with StagedOutput(destination, overwrite=True) as stage:
        if local and local.is_file():
            if progress:
                progress(f"Verifying {entry.label}…")
            copy_verified(local, stage.path, sha256, cancel_check)
        else:
            _download(url, stage.path, sha256=sha256, label=entry.label, progress=progress, cancel_check=cancel_check)
        check_cancel(cancel_check)
    return stage.output


def install_feature_file(source: Path, *, progress=None, cancel_check=None) -> tuple[ModelEntry, Path]:
    if progress:
        progress(f"Verifying {source.name}…")
    digest = _fingerprint(source, cancel_check=cancel_check)
    office = next((release for release in office_downloads() if release.sha256 == digest), None)
    if office is not None and office != office_download():
        raise ValueError(f"This Office file is for {office.architecture}. Save the version for this computer.")
    entry = next((item for item in catalog() if transferable(item) and item.sha256.lower() == digest), None)
    if entry is None:
        raise ValueError("This file does not match a verified download for this version of Shadow.")
    if is_installed(entry):
        folder = entry_path(entry)
        return entry, folder.parent if entry.kind == "office" else folder
    if entry.kind == "office":
        binary = install_office(progress, cancel_check, archive_file=source)
        return entry, binary.parent

    folder = model_directories()[0] / entry.folder
    with StagedOutput(folder / entry.files[0][1], overwrite=True) as stage:
        copy_verified(source, stage.path, entry.sha256, cancel_check)
        check_cancel(cancel_check)
    return entry, folder
