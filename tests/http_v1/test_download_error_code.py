"""The wire holds a download's ``errorCode``, never the client's ``errorReason`` (i18n W-1)."""

from __future__ import annotations

from personalscraper.api.torrent._base import TorrentErrorCode
from personalscraper.http_v1.models.downloads import DownloadModel


def test_the_body_serves_error_code_and_no_error_reason() -> None:
    """``DownloadModel`` has ``errorCode`` and no ``errorReason`` on the wire."""
    fields = DownloadModel.model_fields
    assert "error_code" in fields
    assert "error_reason" not in fields
    schema = DownloadModel.model_json_schema(by_alias=True)
    assert "errorCode" in schema["properties"]
    assert "errorReason" not in schema["properties"]
    assert {"errorCode"} <= set(schema["required"])


def test_the_schema_closes_the_set_of_codes() -> None:
    """The contract lists the five codes, plus null."""
    schema = DownloadModel.model_json_schema(by_alias=True)
    values = {v for branch in schema["$defs"]["TorrentErrorCode"]["enum"] for v in [branch]}
    assert values == {code.value for code in TorrentErrorCode}
