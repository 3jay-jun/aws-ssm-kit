import base64
import hashlib
import os
from pathlib import Path
from typing import BinaryIO
from unittest.mock import Mock

import pytest

from aws_connect.application.app_updates import AppRelease, AppUpdateService, UpdateAsset
from aws_connect.application.operations import OperationContext
from aws_connect.domain.errors import ConfigurationError
from aws_connect.infrastructure import windows_app_update

PAYLOAD = b"fake Setup bytes"
CERTIFICATE = b"fake publisher certificate bytes"


def _prepare(tmp_path: Path) -> tuple[AppUpdateService, AppRelease, Path, Mock]:
    source = Mock()

    def download(
        _release: AppRelease, _asset: UpdateAsset, file: BinaryIO, _context: OperationContext
    ) -> None:
        file.write(PAYLOAD)

    source.download.side_effect = download
    pin = tmp_path / "publisher.sha256"
    updater = windows_app_update.WindowsAppUpdate(tmp_path / "updates", pin)
    release = AppRelease(
        "1.0.6",
        False,
        "https://example.invalid",
        "",
        UpdateAsset("Setup.exe", len(PAYLOAD), hashlib.sha256(PAYLOAD).hexdigest()),
    )
    return (
        AppUpdateService("1.0.5", installed=True, source=source, installer=updater),
        release,
        pin,
        source,
    )


def test_unsigned_distribution_can_download_but_cannot_launch(tmp_path: Path) -> None:
    service, release, _pin, _source = _prepare(tmp_path)
    result = service.download(release, OperationContext())

    assert not result.verified_publisher
    with pytest.raises(ConfigurationError, match="update.signature.invalid"):
        service.launch(result)


@pytest.mark.skipif(os.name != "nt", reason="Windows file locking is required")
def test_launch_revalidates_digest_and_publisher(tmp_path: Path, monkeypatch) -> None:
    service, release, pin, _source = _prepare(tmp_path)
    pin.write_text(hashlib.sha256(CERTIFICATE).hexdigest(), encoding="ascii")
    verify = Mock(return_value=base64.b64encode(CERTIFICATE).decode("ascii"))
    launch = Mock()
    monkeypatch.setattr(windows_app_update, "powershell", verify)
    monkeypatch.setattr(os, "startfile", launch)
    downloaded = service.download(release, OperationContext())
    setup = next(downloaded.directory.glob("*.exe"))

    service.launch(downloaded)

    launch.assert_called_once_with(setup, "runas")
    assert verify.call_count == 2
    launch.reset_mock()
    verify.return_value = base64.b64encode(b"different publisher").decode("ascii")
    with pytest.raises(ConfigurationError, match="update.signature.invalid"):
        service.launch(downloaded)
    setup.write_bytes(b"modified")
    with pytest.raises(ConfigurationError, match="update.integrity.invalid"):
        service.launch(downloaded)
    launch.assert_not_called()


def test_failed_or_cancelled_download_does_not_replace_prior_file(tmp_path: Path) -> None:
    service, release, _pin, source = _prepare(tmp_path)
    previous = service.download(release, OperationContext())
    setup = next(previous.directory.glob("*.exe"))
    source.download.side_effect = None

    with pytest.raises(ConfigurationError, match="update.integrity.invalid"):
        service.download(release, OperationContext())

    assert setup.read_bytes() == PAYLOAD
    assert list(previous.directory.iterdir()) == [setup]
