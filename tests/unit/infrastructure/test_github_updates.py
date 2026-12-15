from http.client import HTTPMessage
from io import BytesIO
from unittest.mock import Mock
from urllib.request import Request

import pytest

from aws_connect.application.operations import OperationContext
from aws_connect.domain.errors import ConfigurationError
from aws_connect.infrastructure.github_updates import (
    GitHubUpdateSource,
    _parse_release,
    _ReleaseRedirect,
)


def row() -> dict:
    return {
        "draft": False,
        "tag_name": "v1.0.6",
        "prerelease": False,
        "html_url": "https://example.invalid/malicious",
        "assets": [
            {
                "name": "aws-connect-1.0.6-windows-x64-Setup.exe",
                "state": "uploaded",
                "size": 4,
                "digest": "sha256:" + "1" * 64,
                "browser_download_url": "https://example.invalid/payload",
            }
        ],
    }


def test_builds_fixed_origin_links_and_rejects_redirects_to_other_hosts() -> None:
    release = _parse_release(row())
    assert release is not None and release.setup is not None
    assert release.page_url == "https://github.com/3jay-jun/aws-ssm-kit/releases/tag/v1.0.6"
    handler = _ReleaseRedirect()
    request = Request(release.page_url)

    with pytest.raises(ConfigurationError, match="update.source.invalid"):
        handler.redirect_request(
            request, BytesIO(), 302, "Found", HTTPMessage(), "https://github.com.evil.invalid/file"
        )

    redirected = handler.redirect_request(
        request,
        BytesIO(),
        302,
        "Found",
        HTTPMessage(),
        "https://release-assets.githubusercontent.com/file",
    )
    assert redirected is not None


def test_download_uses_canonical_asset_and_rejects_incomplete_payload() -> None:
    release = _parse_release(row())
    assert release is not None and release.setup is not None
    source = GitHubUpdateSource()
    source._http = Mock()
    source._http.open.return_value = BytesIO(b"bad")
    destination = BytesIO()

    with pytest.raises(ConfigurationError, match="update.integrity.invalid"):
        source.download(release, release.setup, destination, OperationContext())

    request = source._http.open.call_args.args[0]
    assert request.full_url == (
        "https://github.com/3jay-jun/aws-ssm-kit/releases/download/v1.0.6/"
        "aws-connect-1.0.6-windows-x64-Setup.exe"
    )


def test_drafts_and_assets_without_valid_digests_are_excluded() -> None:
    candidate = row()
    assert _parse_release({**candidate, "draft": True}) is None
    candidate["assets"][0].pop("digest")
    result = _parse_release(candidate)
    assert result is not None and result.setup is None
