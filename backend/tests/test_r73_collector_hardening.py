from __future__ import annotations

import io
import logging
import tarfile
import zipfile
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import httpx
import pytest

from app import collector
from app.store import Store


class ChunkedBody(httpx.SyncByteStream):
    def __init__(self, *chunks: bytes) -> None:
        self.chunks = chunks
        self.read_count = 0
        self.closed = False

    def __iter__(self) -> Iterator[bytes]:
        for chunk in self.chunks:
            self.read_count += 1
            yield chunk

    def close(self) -> None:
        self.closed = True


@pytest.mark.parametrize(("length", "expected_reads"), [(None, 2), ("8", 2), ("9", 0)])
def test_oversize_http_body_aborts_and_closes_stream(monkeypatch: pytest.MonkeyPatch, length: str | None, expected_reads: int) -> None:
    monkeypatch.setattr(collector, "MAX_COLLECTOR_RESPONSE_BYTES", 8)
    stream = ChunkedBody(b"12345678", b"9", b"unread")
    headers = {"Content-Length": length} if length else {}
    transport = httpx.MockTransport(lambda request: httpx.Response(200, headers=headers, stream=stream))
    with collector._client(transport) as client, pytest.raises(collector._CollectorRequestError, match="响应超过 8 字节"):
        collector._get_response(client, collector._HOWTOCOOK_TREE)
    assert stream.closed
    assert stream.read_count == expected_reads


def test_http_body_at_limit_is_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    body = b'{"ok":1}'
    monkeypatch.setattr(collector, "MAX_COLLECTOR_RESPONSE_BYTES", len(body))
    stream = ChunkedBody(body[:3], body[3:])
    transport = httpx.MockTransport(lambda request: httpx.Response(200, stream=stream))
    with collector._client(transport) as client:
        assert collector._get_json(client, collector._HOWTOCOOK_TREE) == {"ok": 1}
    assert stream.closed


def test_http_content_decoder_is_not_used_for_unsolicited_encoding() -> None:
    stream = ChunkedBody(b"unread")

    def upstream(request: httpx.Request) -> httpx.Response:
        assert request.headers["Accept-Encoding"] == "identity"
        return httpx.Response(200, headers={"Content-Encoding": "gzip"}, stream=stream)

    with collector._client(httpx.MockTransport(upstream)) as client:
        with pytest.raises(collector._CollectorRequestError, match="不支持的 HTTP 内容编码"):
            collector._get_response(client, collector._HOWTOCOOK_TREE)
    assert stream.closed and stream.read_count == 0


_MARKDOWN = "# 验收用豆角炒豆干的做法\n\n## 原料\n- 豆角 200 克\n- 豆干 150 克\n\n## 操作\n- 豆角与豆干切开后翻炒。\n".encode()
_RECIPE_PATH = "fixture/dishes/vegetable_dish/豆角炒豆干.md"
_DEEP_JSON = b"[" * 20_000 + b"0" + b"]" * 20_000


def _archive(kind: str, files: list[tuple[str, bytes]]) -> bytes:
    output = io.BytesIO()
    if kind == "zip":
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path, body in files:
                archive.writestr(path, body)
    else:
        with tarfile.open(fileobj=output, mode="w:gz") as archive:
            for path, body in files:
                member = tarfile.TarInfo(path)
                member.size = len(body)
                archive.addfile(member, io.BytesIO(body))
    return output.getvalue()


def _read_archive(content: bytes) -> list[collector._RecipeRecord]:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=content))
    with collector._client(transport) as client:
        return collector._markdown_archive(
            client, collector._HOWTOCOOK_REPO, "master", lambda path: path.startswith("dishes/"), collector.parse_howtocook_markdown_text,
        )


@pytest.mark.parametrize("kind", ["zip", "tar"])
def test_supported_archives_parse_valid_recipe(kind: str) -> None:
    records = _read_archive(_archive(kind, [(_RECIPE_PATH, _MARKDOWN)]))
    assert [(recipe.name, path) for recipe, _, path in records] == [("验收用豆角炒豆干", _RECIPE_PATH.split("/", 1)[1])]


@pytest.mark.parametrize("kind", ["zip", "tar"])
@pytest.mark.parametrize("limit", ["entries", "bytes"])
def test_archive_rejects_whole_source_when_total_budget_is_exceeded(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, kind: str, limit: str,
) -> None:
    files = [(_RECIPE_PATH, _MARKDOWN), ("fixture/ignored.bin", b"a" * 16_384), ("fixture/also-ignored.bin", b"b" * 16_384)]
    if limit == "entries":
        monkeypatch.setattr(collector, "MAX_ARCHIVE_ENTRIES", 2)
        expected = "归档条目数超过上限"
    else:
        monkeypatch.setattr(collector, "MAX_ARCHIVE_TOTAL_BYTES", 24_576)
        expected = "归档总解压字节超过上限"
    assert _read_archive(_archive(kind, files)) == []
    assert expected in caplog.text


def test_zip_directory_count_is_enforced_before_allocating_entry_objects(monkeypatch: pytest.MonkeyPatch) -> None:
    content = bytearray(_archive("zip", [("fixture/one", b""), ("fixture/two", b"")]))
    # Both count fields in this comment-free end record understate the directory size.
    content[-14:-10] = b"\x01\x00\x01\x00"
    monkeypatch.setattr(collector, "MAX_ARCHIVE_ENTRIES", 1)

    def forbidden_zip_open(*args: object, **kwargs: object) -> None:
        pytest.fail("ZIP entries were allocated before checking the directory count")

    monkeypatch.setattr(collector.zipfile, "ZipFile", forbidden_zip_open)
    with pytest.raises(collector._ArchiveError, match="归档条目数超过上限"):
        list(collector._archive_documents(bytes(content), lambda _: True))


def test_tar_metadata_is_bounded_before_parsing(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w:gz", pax_headers={"comment": "a" * 300}) as archive:
        member = tarfile.TarInfo("fixture/dishes/vegetable_dish/recipe.md")
        member.size = len(_MARKDOWN)
        archive.addfile(member, io.BytesIO(_MARKDOWN))
    monkeypatch.setattr(collector, "_MAX_TAR_METADATA_ENTRY_BYTES", 200)
    assert _read_archive(output.getvalue()) == []
    assert "归档元数据超过上限" in caplog.text


@pytest.mark.parametrize("kind", ["zip", "tar"])
@pytest.mark.parametrize("path", ["../escape.md", "fixture/dishes/../../escape.md", "/absolute.md", "C:/absolute.md", r"fixture\..\escape.md"])
def test_archive_rejects_traversal_before_removing_repository_prefix(kind: str, path: str, caplog: pytest.LogCaptureFixture) -> None:
    assert _read_archive(_archive(kind, [(_RECIPE_PATH, _MARKDOWN), (path, _MARKDOWN)])) == []
    assert "归档条目路径不安全" in caplog.text


@pytest.mark.parametrize("location", ["http://127.0.0.1/", "http://169.254.169.254/", "https://outside.example/", "/another-endpoint"])
def test_redirect_is_rejected_without_reading_body_or_contacting_target(location: str) -> None:
    stream = ChunkedBody(b"unread redirect")
    requests = []

    def upstream(request: httpx.Request) -> httpx.Response:
        requests.append(request.url)
        return httpx.Response(302, headers={"Location": location}, stream=stream)

    with collector._client(httpx.MockTransport(upstream)) as client:
        with pytest.raises(collector._CollectorRequestError, match="重定向已阻止"):
            collector._get_response(client, collector._HOWTOCOOK_TREE)
    assert requests == [httpx.URL(collector._HOWTOCOOK_TREE)]
    assert stream.closed and stream.read_count == 0


def test_sensitive_query_redaction_preserves_other_url_components() -> None:
    url = f"{collector._AMAP_URL}/place/text?key=one&API_KEY=two&%74oken=three;secret=four&key=five&city=Shanghai#place"
    assert collector._redact_url(url) == f"{collector._AMAP_URL}/place/text?key=***&API_KEY=***&%74oken=***;secret=***&key=***&city=Shanghai#place"


@pytest.mark.parametrize("failure", ["http_status", "transport"])
def test_amap_key_is_redacted_in_info_logs_and_errors(caplog: pytest.LogCaptureFixture, failure: str) -> None:
    caplog.set_level(logging.DEBUG)
    key = "fixture-private-amap-value"

    def upstream(request: httpx.Request) -> httpx.Response:
        assert request.url.params["key"] == key
        logging.getLogger("httpcore.http11").debug("upstream echoed %s", request.url)
        if failure == "transport":
            raise httpx.ConnectError(f"request failed for {request.url}", request=request)
        return httpx.Response(403, extensions={"reason_phrase": str(request.url).encode()})

    with collector._client(httpx.MockTransport(upstream)) as client:
        with pytest.raises(collector._CollectorRequestError, match=r"key=\*\*\*") as error:
            collector._get_response(client, f"{collector._AMAP_URL}/place/text", key=key)
        assert collector._amap_pois(client, "五角场", "上海", key) == []
    assert key not in caplog.text
    assert key not in str(error.value)
    assert error.value.__suppress_context__ or error.value.__context__ is None
    assert "key=***" in caplog.text
    if failure == "http_status":
        assert any(record.levelno == logging.INFO and "key=***" in record.getMessage() for record in caplog.records)


@pytest.mark.parametrize("failure", ["deep_json", "parser", "malformed_result"])
def test_failed_recipe_source_is_isolated_and_healthy_source_is_committed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, failure: str,
) -> None:
    def upstream(request: httpx.Request) -> httpx.Response:
        if request.url.host == "codeload.github.com":
            return httpx.Response(503)
        if request.url.host == "api.github.com":
            return httpx.Response(200, content=_DEEP_JSON)
        assert request.url.path.endswith(collector._YUNYOUJUN_PATH)
        csv = "id,name,stuff,methods,link\n1,验收用莴笋炒蚕豆,莴笋、蚕豆,炒,https://recipes.example/one?token=fixture-secret\n"
        return httpx.Response(200, text=csv)

    if failure == "parser":
        def broken_parser(*args: object, **kwargs: object) -> None:
            raise RuntimeError("untrusted parser detail key=fixture-secret")

        monkeypatch.setattr(collector, "_howtocook_recipes", broken_parser)
    elif failure == "malformed_result":
        recipe = collector.parse_howtocook_markdown_text(_MARKDOWN.decode(), _RECIPE_PATH.split("/", 1)[1])
        assert recipe is not None
        monkeypatch.setattr(collector, "_howtocook_recipes", lambda *args, **kwargs: [(recipe, "fixture", _RECIPE_PATH), None])

    with closing(Store(tmp_path / "recipes.sqlite")) as store:
        synced = collector.sync_open_recipe_sources(store, sources=["howtocook", "yunyoujun_cook"], transport=httpx.MockTransport(upstream))
        assert synced == 1
        assert store.count_synced_recipes_by_source() == {collector._YUNYOUJUN_REPO: 1}
        assert [(recipe.name, recipe.source_url) for recipe in store.list_synced_recipes()] == [
            ("验收用莴笋炒蚕豆", "https://recipes.example/one?token=***"),
        ]
    error = {"deep_json": "RecursionError", "parser": "RuntimeError", "malformed_result": "TypeError"}[failure]
    assert f"菜谱来源同步失败 (howtocook): {error}" in caplog.text
    assert "fixture-secret" not in caplog.text


def test_deep_json_is_handled_by_optional_json_collectors() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=_DEEP_JSON))
    with collector._client(transport) as client:
        assert collector._get_json(client, collector._WEATHER_URL) == {}
