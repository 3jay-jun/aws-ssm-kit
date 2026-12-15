"""Read public releases and stream only official AWS-SSM-KIT Setup assets."""

import json
from http.client import HTTPException, HTTPMessage
from re import fullmatch
from typing import IO, BinaryIO
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from aws_connect.application.app_updates import AppRelease, UpdateAsset, version_key
from aws_connect.application.operations import OperationContext
from aws_connect.domain.errors import AwsNetworkError, ConfigurationError

REPOSITORY = "3jay-jun/aws-ssm-kit"
_RELEASES_URL = f"https://github.com/{REPOSITORY}/releases"
_RELEASES_API = f"https://api.github.com/repos/{REPOSITORY}/releases?per_page=100"
_ASSET_HOSTS = {"release-assets.githubusercontent.com", "objects.githubusercontent.com"}
_MAX_METADATA = 4 * 1024 * 1024
_MAX_SETUP = 512 * 1024 * 1024
_CHUNK = 256 * 1024


class _ReleaseRedirect(HTTPRedirectHandler):
    def redirect_request(
        self, req: Request, fp: IO[bytes], code: int, msg: str, headers: HTTPMessage, newurl: str
    ) -> Request | None:
        destination = urlsplit(newurl)
        origin = urlsplit(req.full_url)
        if (
            origin.netloc not in _ASSET_HOSTS | {"github.com"}
            or destination.scheme != "https"
            or destination.netloc not in _ASSET_HOSTS
        ):
            raise ConfigurationError("update.source.invalid", "Untrusted release redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class GitHubUpdateSource:
    def __init__(self) -> None:
        self._http = build_opener(_ReleaseRedirect())
        self._headers = {"User-Agent": "aws-ssm-kit-update"}

    def releases(self) -> list[AppRelease]:
        request = Request(
            _RELEASES_API,
            headers={**self._headers, "Accept": "application/vnd.github+json"},
        )
        try:
            with self._http.open(request, timeout=15) as response:
                payload = response.read(_MAX_METADATA + 1)
        except (OSError, HTTPException) as error:
            raise AwsNetworkError("update.network.failed", "GitHub release check failed") from error
        try:
            rows = json.loads(payload) if len(payload) <= _MAX_METADATA else None
        except (ValueError, RecursionError) as error:
            raise ConfigurationError("update.source.invalid", "Invalid release metadata") from error
        if not isinstance(rows, list):
            raise ConfigurationError("update.source.invalid", "Invalid release metadata")
        return [release for row in rows if (release := _parse_release(row)) is not None]

    def download(
        self,
        release: AppRelease,
        asset: UpdateAsset,
        destination: BinaryIO,
        context: OperationContext,
    ) -> None:
        if (
            version_key(release.version) is None
            or asset.name != _setup_name(release.version)
            or not 0 < asset.size <= _MAX_SETUP
        ):
            raise ConfigurationError("update.source.invalid", "Invalid Setup asset")
        tag = quote(f"v{release.version}", safe="")
        request = Request(
            f"{_RELEASES_URL}/download/{tag}/{quote(asset.name, safe='')}",
            headers=self._headers,
        )
        completed = 0
        try:
            with self._http.open(request, timeout=15) as response:
                while True:
                    context.raise_if_cancelled()
                    chunk = response.read(_CHUNK)
                    if not chunk:
                        break
                    completed += len(chunk)
                    if completed > asset.size:
                        raise ConfigurationError(
                            "update.integrity.invalid", "Setup exceeds its declared size"
                        )
                    try:
                        destination.write(chunk)
                    except OSError as error:
                        raise ConfigurationError(
                            "update.storage.failed", "Cannot write the Setup download"
                        ) from error
                    context.report(
                        "downloading", "update.downloading", completed=completed, total=asset.size
                    )
        except (OSError, HTTPException) as error:
            raise AwsNetworkError(
                "update.network.failed", "GitHub Setup download failed"
            ) from error
        if completed != asset.size:
            raise ConfigurationError("update.integrity.invalid", "Setup download was incomplete")


def _setup_name(version: str) -> str:
    return f"aws-connect-{version}-windows-x64-Setup.exe"


def _parse_release(row: object) -> AppRelease | None:
    if not isinstance(row, dict) or row.get("draft") is not False:
        return None
    tag, preview, assets = row.get("tag_name"), row.get("prerelease"), row.get("assets")
    if not isinstance(tag, str) or not tag.startswith("v") or type(preview) is not bool:
        return None
    version = tag[1:]
    if version_key(version) is None:
        return None
    setup = None
    for asset in assets if isinstance(assets, list) else ():
        if not isinstance(asset, dict) or asset.get("name") != _setup_name(version):
            continue
        digest, size = asset.get("digest"), asset.get("size")
        if (
            asset.get("state") == "uploaded"
            and isinstance(digest, str)
            and fullmatch(r"sha256:[0-9a-f]{64}", digest)
            and type(size) is int
            and 0 < size <= _MAX_SETUP
        ):
            setup = UpdateAsset(asset["name"], size, digest.removeprefix("sha256:"))
    notes = row.get("body")
    return AppRelease(
        version,
        preview,
        f"{_RELEASES_URL}/tag/{quote(tag, safe='')}",
        notes[:12000] if isinstance(notes, str) else "",
        setup,
    )
