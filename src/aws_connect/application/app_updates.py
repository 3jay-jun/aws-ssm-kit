"""Release selection and the user-initiated Setup workflow."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from re import fullmatch
from typing import BinaryIO, Protocol

from aws_connect.application.operations import OperationContext
from aws_connect.domain.errors import ConfigurationError

type VersionKey = tuple[int, int, int, bool, tuple[tuple[bool, int, str], ...]]


def version_key(version: str) -> VersionKey | None:
    match = fullmatch(
        r"(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})"
        r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
        r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?",
        version,
    )
    if match is None or len(version) > 128:
        return None
    major, minor, patch, preview = match.groups()
    parts: list[tuple[bool, int, str]] = []
    for part in preview.split(".") if preview else ():
        numeric = part.isdecimal()
        if numeric and len(part) > 1 and part.startswith("0"):
            return None
        parts.append((not numeric, int(part) if numeric else 0, "" if numeric else part))
    return int(major), int(minor), int(patch), preview is None, tuple(parts)


@dataclass(frozen=True, slots=True)
class UpdateAsset:
    name: str
    size: int
    sha256: str


@dataclass(frozen=True, slots=True)
class AppRelease:
    version: str
    prerelease: bool
    page_url: str
    notes: str
    setup: UpdateAsset | None


@dataclass(frozen=True, slots=True)
class DownloadedUpdate:
    release: AppRelease
    verified_publisher: bool
    directory: Path


class UpdateSource(Protocol):
    def releases(self) -> Sequence[AppRelease]: ...

    def download(
        self,
        release: AppRelease,
        asset: UpdateAsset,
        destination: BinaryIO,
        context: OperationContext,
    ) -> None: ...


class UpdateInstaller(Protocol):
    def prepare(
        self,
        release: AppRelease,
        asset: UpdateAsset,
        source: UpdateSource,
        context: OperationContext,
    ) -> DownloadedUpdate: ...

    def launch(self, asset: UpdateAsset) -> None: ...


class AppUpdateService:
    def __init__(
        self,
        version: str,
        *,
        installed: bool,
        source: UpdateSource,
        installer: UpdateInstaller,
    ) -> None:
        self.version = version
        self.installed = installed
        self._source = source
        self._installer = installer

    def check(self, *, include_prereleases: bool = False) -> AppRelease | None:
        current = version_key(self.version)
        if current is None:
            raise ConfigurationError(
                "update.version.invalid", "Current application version is invalid"
            )
        latest = None
        newest = current
        for release in self._source.releases():
            key = version_key(release.version)
            if key is None or (not include_prereleases and (release.prerelease or not key[3])):
                continue
            if key > newest:
                newest, latest = key, release
        return latest

    def download(self, release: AppRelease, context: OperationContext) -> DownloadedUpdate:
        context.raise_if_cancelled()
        return self._installer.prepare(release, self._require_setup(release), self._source, context)

    def launch(self, download: DownloadedUpdate) -> None:
        if not download.verified_publisher:
            raise ConfigurationError("update.signature.invalid", "Setup publisher is unverified")
        self._installer.launch(self._require_setup(download.release))

    def _require_setup(self, release: AppRelease) -> UpdateAsset:
        current, candidate = version_key(self.version), version_key(release.version)
        if not self.installed or release.setup is None:
            raise ConfigurationError("update.setup.unavailable", "No Setup for this installation")
        if current is None or candidate is None or candidate <= current:
            raise ConfigurationError("update.version.invalid", "Setup version must be newer")
        return release.setup
