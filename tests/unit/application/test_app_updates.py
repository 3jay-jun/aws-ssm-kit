from unittest.mock import Mock

import pytest

from aws_connect.application.app_updates import AppRelease, AppUpdateService, UpdateAsset
from aws_connect.application.operations import OperationContext
from aws_connect.domain.errors import ConfigurationError


def release(version: str, *, preview: bool = False) -> AppRelease:
    return AppRelease(
        version, preview, "https://example.invalid", "", UpdateAsset("Setup.exe", 1, "0" * 64)
    )


def test_checks_explicit_release_channel_and_compares_versions_numerically() -> None:
    source = Mock()
    source.releases.return_value = [
        release("2.0.0", preview=True),
        release("1.0.9"),
        release("1.0.10"),
    ]
    service = AppUpdateService("1.0.5", installed=True, source=source, installer=Mock())

    assert service.check() == release("1.0.10")
    assert service.check(include_prereleases=True) == release("2.0.0", preview=True)
    source.releases.return_value = [release("2.0.0-rc.2"), release("2.0.0-rc.10")]
    assert service.check() is None
    assert service.check(include_prereleases=True) == release("2.0.0-rc.10")


@pytest.mark.parametrize(
    ("installed", "version", "code"),
    [(False, "1.0.6", "update.setup.unavailable"), (True, "1.0.4", "update.version.invalid")],
)
def test_download_rejects_portable_and_downgrade(installed: bool, version: str, code: str) -> None:
    installer = Mock()
    service = AppUpdateService("1.0.5", installed=installed, source=Mock(), installer=installer)

    with pytest.raises(ConfigurationError, match=code):
        service.download(release(version), OperationContext())

    installer.prepare.assert_not_called()
