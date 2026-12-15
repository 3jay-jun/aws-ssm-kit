"""Download to the per-user cache and launch only the verified Windows Setup."""

from __future__ import annotations

import base64
import ctypes
import hashlib
import os
from pathlib import Path
from re import fullmatch
from tempfile import TemporaryDirectory
from threading import Lock

from aws_connect.application.app_updates import (
    AppRelease,
    DownloadedUpdate,
    UpdateAsset,
    UpdateSource,
)
from aws_connect.application.operations import OperationContext
from aws_connect.domain.errors import ConfigurationError
from aws_connect.infrastructure.windows_file_lock import open_read_locked
from aws_connect.infrastructure.winfsp_installer import powershell

PUBLISHER_PIN_FILENAME = "UPDATE-PUBLISHER.sha256"
INSTALL_MARKER_FILENAME = "INSTALLATION.ini"


class WindowsAppUpdate:
    def __init__(self, cache: Path, publisher_pin: Path) -> None:
        self._cache = cache
        self._setup = cache / "aws-ssm-kit-update-Setup.exe"
        self._publisher_pin = publisher_pin
        self._lock = Lock()

    def prepare(
        self,
        release: AppRelease,
        asset: UpdateAsset,
        source: UpdateSource,
        context: OperationContext,
    ) -> DownloadedUpdate:
        with self._lock:
            try:
                self._cache.mkdir(parents=True, exist_ok=True)
                with TemporaryDirectory(dir=self._cache) as staging:
                    temporary = Path(staging) / self._setup.name
                    with temporary.open("xb") as file:
                        source.download(release, asset, file, context)
                    context.raise_if_cancelled()
                    _verify_digest(temporary, asset)
                    pin = self._read_pin()
                    if pin is not None:
                        _verify_publisher(temporary, pin)
                    context.raise_if_cancelled()
                    if os.name == "nt":
                        # Preserve the Windows Internet zone for manual launches from the cache.
                        Path(f"{temporary}:Zone.Identifier").write_text(
                            "[ZoneTransfer]\r\nZoneId=3\r\n", encoding="ascii", newline=""
                        )
                    temporary.replace(self._setup)
                return DownloadedUpdate(release, pin is not None, self._cache)
            except OSError as error:
                raise ConfigurationError(
                    "update.storage.failed", "Cannot stage Setup locally"
                ) from error

    def launch(self, asset: UpdateAsset) -> None:
        with self._lock:
            pin = self._read_pin()
            if pin is None:
                raise ConfigurationError(
                    "update.signature.invalid", "No approved Setup publisher pin"
                )
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            try:
                handle = open_read_locked(kernel, self._setup)
            except OSError as error:
                raise ConfigurationError(
                    "update.storage.failed", "Cannot lock the downloaded Setup"
                ) from error
            try:
                _verify_digest(self._setup, asset)
                _verify_publisher(self._setup, pin)
                # The fixed local Setup is hash- and signature-verified under the same lock.
                os.startfile(self._setup, "runas")  # nosec B606
            except OSError as error:
                if getattr(error, "winerror", None) == 1223:
                    raise ConfigurationError(
                        "update.launch.cancelled", "Administrator prompt was cancelled"
                    ) from error
                raise ConfigurationError(
                    "update.launch.failed", "Windows could not open Setup"
                ) from error
            finally:
                kernel.CloseHandle(handle)

    def _read_pin(self) -> str | None:
        try:
            pin = self._publisher_pin.read_text(encoding="ascii").strip()
        except FileNotFoundError:
            return None
        except (OSError, UnicodeError) as error:
            raise ConfigurationError(
                "update.signature.invalid", "Cannot read Setup publisher pin"
            ) from error
        if fullmatch(r"[0-9a-f]{64}", pin) is None:
            raise ConfigurationError("update.signature.invalid", "Invalid Setup publisher pin")
        return pin


def _verify_digest(path: Path, asset: UpdateAsset) -> None:
    with path.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    if path.stat().st_size != asset.size or digest != asset.sha256:
        raise ConfigurationError("update.integrity.invalid", "Setup SHA-256 or file length differs")


def _verify_publisher(path: Path, pin: str) -> None:
    try:
        certificate = powershell(
            "$s=Get-AuthenticodeSignature -LiteralPath ([Console]::In.ReadToEnd()); "
            "if($s.Status -ne 'Valid' -or $s.SignatureType -ne 'Authenticode' "
            "-or -not $s.SignerCertificate){exit 1}; "
            "[Convert]::ToBase64String($s.SignerCertificate.RawData)",
            input_text=str(path.resolve()),
        )
        publisher = hashlib.sha256(base64.b64decode(certificate, validate=True)).hexdigest()
    except (ConfigurationError, ValueError) as error:
        raise ConfigurationError(
            "update.signature.invalid", "Windows could not verify Setup"
        ) from error
    if publisher != pin:
        raise ConfigurationError("update.signature.invalid", "Unexpected Setup publisher")
