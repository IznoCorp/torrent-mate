"""Unit tests for ``scripts/probe-c411-drafts.py``, on a stub: no request leaves for any tracker.

The probe is run by the operator with the key that publishes. What it writes goes into a public
repository: names, types, lengths and allow-listed values only. The stub plants a key, a passkey
and an account's identity in its answers, and every test of a written file proves none is there.
It also holds that the probe writes on the site only what a round trip asks, deletes only what it
created itself, and never calls the upload.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import importlib.util
import json
import signal
import sys
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "probe-c411-drafts.py"


def _load() -> Any:
    """Imports the script as a module, despite its hyphenated filename.

    Returns:
        The loaded module.
    """
    spec = importlib.util.spec_from_file_location("probe_c411_drafts", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


probe = _load()

KEY = "PLANTEDuploadkey0123456789"
PASSKEY = "PLANTEDpasskey9876543210ab"
SITE_PASSKEY = "PLANTEDsitepasskey55556666"
USERNAME = "PlantedUserName"
DESCRIPTION = "PLANTEDdescription of a few lines"
NFO = b"PLANTEDnfo content"
ENV = {"C411_UPLOAD_API_KEY": KEY, "C411_PASSKEY": PASSKEY}
SECRETS = (KEY, PASSKEY, SITE_PASSKEY, USERNAME, DESCRIPTION, "PLANTEDnfo", "PLANTEDpieces")
HIS_ID = "4242"


def _torrent(announce: str | None = None) -> bytes:
    """Builds a small private ``.torrent``.

    Args:
        announce: The announce URL, none for a torrent made with the address left empty.

    Returns:
        The bytes.
    """
    pieces = b"PLANTEDpieces01234567"[:20]
    info = b"d6:lengthi5e4:name9:video.mkv12:piece lengthi16384e6:pieces20:" + pieces
    info += b"7:privatei1e6:source4:C411e"
    head = b"d" if announce is None else f"d8:announce{len(announce)}:{announce}".encode()
    return head + b"4:info" + info + b"e"


def _b64(data: bytes) -> str:
    """Encodes bytes as a draft carries them.

    Args:
        data: The bytes.

    Returns:
        The base64 text.
    """
    return base64.b64encode(data).decode()


class _Response:
    """A minimal ``requests.Response`` stand-in."""

    def __init__(self, status: int, body: Any = None) -> None:
        """Builds the answer.

        Args:
            status: HTTP status.
            body: The JSON body, or None for an empty one.
        """
        self.status_code = status
        self.text = "" if body is None else json.dumps(body)
        self.headers = {"Content-Type": "application/json"}


class _FakeC411:
    """Keeps drafts as a site would, with made-up names, and echoes what must not be written."""

    def __init__(self) -> None:
        """Starts with the operator's draft."""
        self.calls: list[dict[str, Any]] = []
        self.drafts: dict[str, dict[str, Any]] = {
            HIS_ID: {
                "title": probe.HIS_TITLE,
                "categoryId": 1,
                "subcategoryId": 6,
                "options": {"1": [4], "2": 10},
                "description": DESCRIPTION,
                "torrentFile": _b64(_torrent(f"https://tracker.invalid/announce/{SITE_PASSKEY}")),
                "nfoFile": _b64(NFO),
                "createdAt": "2026-12-09T10:00:00.000Z",
            }
        }
        self.next_id = 5000
        self.list_status = 200
        self.answers_id = True
        self.create_status = 201
        self.create_id: str | None = None
        self.read_error_for: str | None = None
        self.extra: dict[str, Any] = {}

    def _shown(self, draft_id: str) -> dict[str, Any]:
        """Returns a draft as the site answers it.

        Args:
            draft_id: Its identifier.

        Returns:
            The draft with its owner's identity.
        """
        return {
            "id": int(draft_id),
            **self.drafts[draft_id],
            "user": {"id": 98765, "username": USERNAME},
            **self.extra,
        }

    def request(self, method: str, url: str, **kwargs: Any) -> _Response:
        """Records the call and answers it.

        Args:
            method: The HTTP method.
            url: The absolute URL.
            **kwargs: ``headers``, ``json``, ``timeout``, ``allow_redirects``.

        Returns:
            The answer.
        """
        self.calls.append({"method": method, "url": url, **kwargs})
        path = url.removeprefix("https://c411.org")
        if path.startswith("/api/categories/"):
            values = [{"id": n, "value": f"Value {n}", "slug": f"value-{n}"} for n in range(1, 61)]
            return _Response(200, {"data": [{"id": 1, "name": "Langue", "allowsMultiple": True, "values": values}]})
        if path == "/api/user/drafts":
            if method == "GET":
                if self.list_status != 200:
                    return _Response(self.list_status, {"statusCode": self.list_status, "message": f"no scope {KEY}"})
                listed = [{"id": int(i), "title": d["title"], "owner": USERNAME} for i, d in self.drafts.items()]
                return _Response(200, {"data": listed, "total": len(listed)})
            assert method == "POST"
            if self.create_status >= 300:
                return _Response(self.create_status, {"message": "category is required"})
            draft_id = self.create_id or str(self.next_id)
            self.next_id += 1
            self.drafts.setdefault(draft_id, copy.deepcopy(kwargs["json"]))
            return _Response(201, {"data": {"id": int(draft_id)} if self.answers_id else {}})
        draft_id = path.removeprefix("/api/user/drafts/")
        if method == "GET":
            if draft_id == self.read_error_for:
                raise OSError(f"connection lost {KEY}")
            if draft_id not in self.drafts:
                return _Response(404, {"statusCode": 404, "message": "Draft not found"})
            return _Response(200, {"data": self._shown(draft_id)})
        assert method == "DELETE"
        return _Response(204 if self.drafts.pop(draft_id, None) is not None else 404)

    def made(self, method: str) -> list[str]:
        """Returns the paths of one method's calls.

        Args:
            method: The HTTP method.

        Returns:
            The paths, in order.
        """
        return [c["url"].removeprefix("https://c411.org") for c in self.calls if c["method"] == method]


def _written(out: Path) -> str:
    """Returns every written file's text.

    Args:
        out: The directory.

    Returns:
        The texts, joined.
    """
    return "\n".join(path.read_text(encoding="utf-8") for path in sorted(out.glob("*")))


def _file(out: Path, name: str) -> dict[str, Any]:
    """Reads one written file.

    Args:
        out: The directory.
        name: The file's name.

    Returns:
        Its content.
    """
    return json.loads((out / name).read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def _assert_nothing_private(out: Path, said: list[str]) -> None:
    """Holds that neither a file nor a line of output carries what must stay.

    Args:
        out: The directory written.
        said: What the probe printed.
    """
    text = _written(out) + "\n".join(said)
    for secret in (*SECRETS, _b64(NFO), _b64(_torrent())[:24]):
        assert secret not in text


def _assert_only_the_drafts_and_the_options(site: _FakeC411) -> None:
    """Holds where the key went: a header, on the drafts and the options, never the upload.

    Args:
        site: The stub.
    """
    assert site.calls
    for call in site.calls:
        assert call["headers"]["Authorization"] == f"Bearer {KEY}"
        assert KEY not in call["url"]
        assert call["allow_redirects"] is False
        path = call["url"].removeprefix("https://c411.org")
        assert path.startswith(("/api/user/drafts", "/api/categories/")) and "/api/torrents" not in path


# ---------------------------------------------------------------------------
# --read
# ---------------------------------------------------------------------------


def test_read_asks_three_things_and_writes_names_not_contents(tmp_path: Path) -> None:
    """The list, his draft, its sub-category's options; nothing is written on the site."""
    site, said = _FakeC411(), []

    assert probe.read(ENV, session=site, out_dir=tmp_path, say=said.append) == 0

    assert site.made("GET") == ["/api/user/drafts", f"/api/user/drafts/{HIS_ID}", "/api/categories/6/options"]
    assert [c["method"] for c in site.calls] == ["GET", "GET", "GET"]
    _assert_only_the_drafts_and_the_options(site)
    _assert_nothing_private(tmp_path, said)
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "drafts-list.json",
        "drafts-options.json",
        "drafts-read.json",
    ]
    record = _file(tmp_path, "drafts-read.json")
    assert (record["request"], record["status"]) == ("GET /api/user/drafts/{id}", 200)
    draft = record["body"]["data"]
    assert draft["title"] == probe.HIS_TITLE
    assert (draft["categoryId"], draft["subcategoryId"], draft["options"]) == (1, 6, {"1": [4], "2": 10})
    assert draft["createdAt"] == "2026-12-09T10:00:00.000Z"
    assert draft["description"] == f"<str:{len(DESCRIPTION)}>"
    assert draft["id"] == "<int:4>" and draft["user"] == {"id": "<int:5>", "username": f"<str:{len(USERNAME)}>"}


def test_read_says_of_a_torrent_its_hash_private_source_and_announce(tmp_path: Path) -> None:
    """Not the announce itself, which carries the passkey."""
    probe.read(ENV, session=_FakeC411(), out_dir=tmp_path, say=lambda _line: None)

    draft = _file(tmp_path, "drafts-read.json")["body"]["data"]
    info = _torrent().split(b"4:info", 1)[1][:-1]
    assert draft["torrentFile"]["torrent"] == {
        "info_hash": hashlib.sha1(info).hexdigest(),
        "private": True,
        "source": "C411",
        "announce": True,
    }
    assert draft["nfoFile"].startswith("<str:")


def test_read_keeps_the_public_catalogue_and_cuts_a_long_list(tmp_path: Path) -> None:
    """Option ids and labels are the site's own catalogue."""
    probe.read(ENV, session=_FakeC411(), out_dir=tmp_path, say=lambda _line: None)

    option = _file(tmp_path, "drafts-options.json")["body"]["data"][0]
    assert (option["id"], option["name"], option["allowsMultiple"]) == (1, "Langue", True)
    assert option["values"][0] == {"id": 1, "value": "Value 1", "slug": "value-1"}
    assert len(option["values"]) == probe.LIST_KEPT + 1 and option["values"][-1] == f"<{60 - probe.LIST_KEPT} more>"


def test_read_of_a_draft_that_is_gone_records_what_it_answers(tmp_path: Path) -> None:
    """Step 5: the id is the one of its page's address."""
    site, said = _FakeC411(), []
    site.drafts.clear()

    assert probe.read(ENV, session=site, out_dir=tmp_path, draft_id=HIS_ID, say=said.append) == 0

    assert sorted(p.name for p in tmp_path.iterdir()) == ["drafts-gone.json", "drafts-list-gone.json"]
    gone = _file(tmp_path, "drafts-gone.json")
    assert (gone["status"], gone["body"]["message"]) == (404, "Draft not found")
    _assert_nothing_private(tmp_path, said)


def test_a_refused_draft_is_not_recorded_as_a_gone_one(tmp_path: Path) -> None:
    """Only « no such draft » says it is gone: a refusal keeps its own name and fails."""
    site = _FakeC411()
    original = site.request

    def refusing(method: str, url: str, **kwargs: Any) -> _Response:
        answer = original(method, url, **kwargs)
        return _Response(403, {"message": "no scope"}) if url.endswith(f"/drafts/{HIS_ID}") else answer

    site.request = refusing  # type: ignore[method-assign]

    assert probe.read(ENV, session=site, out_dir=tmp_path, say=lambda _line: None) == 1

    assert sorted(p.name for p in tmp_path.iterdir()) == ["drafts-list.json", "drafts-read.json"]
    assert _file(tmp_path, "drafts-read.json")["status"] == 403


def test_read_records_a_refused_list_and_stops(tmp_path: Path) -> None:
    """R3: which key is refused, in the site's words, without the key."""
    site, said = _FakeC411(), []
    site.list_status = 403

    assert probe.read(ENV, session=site, out_dir=tmp_path, say=said.append) == 1

    assert len(site.calls) == 1
    record = _file(tmp_path, "drafts-list.json")
    assert record["status"] == 403 and record["body"]["message"].startswith("no scope")
    _assert_nothing_private(tmp_path, said)


def test_read_without_a_draft_of_that_title_asks_nothing_more(tmp_path: Path) -> None:
    """The list is recorded and the probe says what it looked for."""
    site, said = _FakeC411(), []
    site.drafts[HIS_ID]["title"] = "Something else"

    assert probe.read(ENV, session=site, out_dir=tmp_path, say=said.append) == 1

    assert len(site.calls) == 1 and probe.HIS_TITLE in "\n".join(said)
    assert "Something else" not in _written(tmp_path)


@pytest.mark.parametrize("draft_id", ["../../torrents", "a/b", "", "x?y=1"])
def test_an_identifier_that_is_not_one_leaves_for_no_path(tmp_path: Path, draft_id: str) -> None:
    """An id is a path segment and nothing else."""
    site, said = _FakeC411(), []

    assert probe.read(ENV, session=site, out_dir=tmp_path, draft_id=draft_id, say=said.append) == 1

    assert all("/api/user/drafts/" not in c["url"] for c in site.calls) and list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("planted", [KEY.replace("P", "%50", 1), USERNAME])
def test_what_survives_in_a_kept_value_refuses_the_whole_set(tmp_path: Path, planted: str) -> None:
    """The capture script's final scan: a key once decoded, or a dropped value, writes nothing."""
    site, said = _FakeC411(), []
    site.extra = {"status": planted}

    assert probe.read(ENV, session=site, out_dir=tmp_path, say=said.append) == 1

    assert list(tmp_path.iterdir()) == []
    assert planted not in "\n".join(said)
    assert "drafts-read.json" in said[-1]
    assert ("« status »" in said[-1]) is (planted == USERNAME)


def test_a_key_named_after_the_account_is_not_written(tmp_path: Path) -> None:
    """A map keyed by an identity keeps its shape, not the name."""
    site = _FakeC411()
    site.extra = {"byUser": {USERNAME: 1}, "weird key!": 2}

    probe.read(ENV, session=site, out_dir=tmp_path, say=lambda _line: None)

    draft = _file(tmp_path, "drafts-read.json")["body"]["data"]
    assert list(draft["byUser"]) == ["DROPPED_KEY0"] and "weird key!" not in draft


def test_a_key_is_written_only_when_it_cannot_hold_an_identity(tmp_path: Path) -> None:
    """None of these is a value anywhere: the key alone must say it is not written."""
    site = _FakeC411()
    others = ["SomeoneElse", "PLANTEDotherkeypasskey000111", "98765", "jane_doe", "u-42", "someone@host.invalid"]
    site.extra = {"byUser": {name: 1 for name in others}, "uploaderNote": "a note of ten"}

    probe.read(ENV, session=site, out_dir=tmp_path, say=lambda _line: None)

    text = _written(tmp_path)
    assert [name for name in others if f'"{name}"' in text] == []
    draft = _file(tmp_path, "drafts-read.json")["body"]["data"]
    assert list(draft["byUser"]) == [f"DROPPED_KEY{n}" for n in range(len(others))]
    assert draft["uploaderNote"] == "<str:13>" and list(draft["options"]) == ["1", "2"]


def test_a_key_the_site_adds_to_a_copy_is_not_listed_by_its_name(tmp_path: Path) -> None:
    """Neither in what was read back, nor in the comparison."""
    site, said = _FakeC411(), []
    site.extra = {"SomeoneElse": 1}

    assert _round_trip(site, tmp_path, said) == 0

    assert "SomeoneElse" not in _written(tmp_path)
    assert _file(tmp_path, "drafts-copy-compare.json")["not_sent"] == ["id", "user"]


def test_a_name_given_on_the_command_line_is_written(tmp_path: Path) -> None:
    """He read it in the site's own page: it is a field's name."""
    site, said = _FakeC411(), []

    assert _round_trip(site, tmp_path, said, set_texts={"zzqPayload.zzqInner": "text"}) == 0

    sent = _file(tmp_path, "drafts-copy-sent.json")["body"]
    assert sent["zzqPayload"] == {"zzqInner": "<str:4>"}


# ---------------------------------------------------------------------------
# --round-trip
# ---------------------------------------------------------------------------

SEND = ["title", "categoryId", "subcategoryId", "options", "description", "torrentFile", "nfoFile"]
WITHOUT = ["categoryId", "subcategoryId", "options"]


def _round_trip(site: _FakeC411, out: Path, said: list[str], **kwargs: Any) -> int:
    """Runs the round trip with the names the stub's read gives.

    Args:
        site: The stub.
        out: Where it writes.
        said: Where its lines go.
        **kwargs: Overrides.

    Returns:
        The exit code.
    """
    arguments: dict[str, Any] = {"send": SEND, "without": WITHOUT, **kwargs}
    return probe.round_trip(ENV, session=site, out_dir=out, say=said.append, **arguments)  # type: ignore[no-any-return]


def test_two_copies_are_created_read_back_and_deleted_by_their_own_ids(tmp_path: Path) -> None:
    """His draft is read and never written; nothing of the round trip stays."""
    site, said = _FakeC411(), []
    his = copy.deepcopy(site.drafts[HIS_ID])

    assert _round_trip(site, tmp_path, said) == 0

    assert site.made("DELETE") == ["/api/user/drafts/5000", "/api/user/drafts/5001"]
    assert site.drafts == {HIS_ID: his}
    first, second = [c["json"] for c in site.calls if c["method"] == "POST"]
    assert first == {**{name: his[name] for name in SEND}, "title": probe.COPY_TITLE}
    kept = [name for name in SEND if name not in WITHOUT]
    assert second == {**{name: his[name] for name in kept}, "title": probe.BARE_TITLE}
    methods = [c["method"] for c in site.calls]
    assert methods == ["GET", "GET", "POST", "GET", "DELETE", "POST", "GET", "DELETE", "GET"]
    _assert_only_the_drafts_and_the_options(site)
    _assert_nothing_private(tmp_path, said)
    compared = _file(tmp_path, "drafts-copy-compare.json")
    assert compared["fields"] == {name: "same" for name in SEND}
    assert compared["not_sent"] == ["id", "user"]
    sent = _file(tmp_path, "drafts-copy-sent.json")["body"]
    assert sorted(sent) == sorted(SEND) and sent["title"] == probe.COPY_TITLE
    assert _file(tmp_path, "drafts-list-after.json")["left"] == []


def test_a_copy_that_comes_back_changed_is_said_field_by_field(tmp_path: Path) -> None:
    """A torrent rewritten by the site differs, and its facts say how."""
    site, said = _FakeC411(), []
    original = site.request

    def rewriting(method: str, url: str, **kwargs: Any) -> _Response:
        answer = original(method, url, **kwargs)
        if method == "POST":
            kept = site.drafts["5000" if "5000" in site.drafts else "5001"]
            kept["torrentFile"] = _b64(_torrent().replace(b"4:C411", b"4:ELSE"))
            kept.pop("nfoFile", None)
        return answer

    site.request = rewriting  # type: ignore[method-assign]

    assert _round_trip(site, tmp_path, said) == 0

    compared = _file(tmp_path, "drafts-copy-compare.json")
    assert compared["fields"]["torrentFile"] == "differs" and compared["fields"]["nfoFile"] == "absent"
    read_back = _file(tmp_path, "drafts-copy-read.json")["body"]["data"]
    assert read_back["torrentFile"]["torrent"]["source"] == "ELSE"


def test_names_the_read_does_not_give_come_from_the_command_line(tmp_path: Path) -> None:
    """A file's bytes and a text, under the names the site's page sends."""
    site, said = _FakeC411(), []
    nfo = tmp_path / "release.nfo"
    nfo.write_bytes(NFO)
    out = tmp_path / "out"

    code = _round_trip(
        site,
        out,
        said,
        send=["title", "description"],
        without=["description"],
        set_files={"nfoData": nfo},
        set_texts={"nfo.name": "release.nfo"},
    )

    assert code == 0
    first = next(c["json"] for c in site.calls if c["method"] == "POST")
    assert first["nfoData"] == _b64(NFO) and first["nfo"] == {"name": "release.nfo"}
    _assert_nothing_private(out, said)


@pytest.mark.parametrize(
    "arguments",
    [{"send": ["title", "torrent"]}, {"without": ["category"]}, {"send": ["description"]}, {"without": ["title"]}],
)
def test_a_name_nobody_gave_is_never_tried(tmp_path: Path, arguments: dict[str, Any]) -> None:
    """A name the read does not give, or a copy without its title: nothing is created."""
    site, said = _FakeC411(), []

    assert _round_trip(site, tmp_path, said, **arguments) == 1

    assert site.made("POST") == [] and site.made("DELETE") == []


def test_a_creation_that_gives_no_id_deletes_nothing_and_stops(tmp_path: Path) -> None:
    """Nothing is deleted by its title: he is told what may be left."""
    site, said = _FakeC411(), []
    site.answers_id = False

    assert _round_trip(site, tmp_path, said) == 1

    assert len(site.made("POST")) == 1 and site.made("DELETE") == []
    assert probe.COPY_TITLE in "\n".join(said)
    assert (tmp_path / "drafts-copy-create.json").exists()


@pytest.mark.parametrize("given", [HIS_ID, "1111"])
def test_an_id_that_was_there_before_is_never_deleted(tmp_path: Path, given: str) -> None:
    """A creation that answers an existing draft's id changes nothing of it."""
    site, said = _FakeC411(), []
    site.drafts["1111"] = {"title": "Another of his"}
    site.create_id = given

    assert _round_trip(site, tmp_path, said) == 1

    assert site.made("DELETE") == [] and set(site.drafts) == {HIS_ID, "1111"}


def test_a_copy_is_deleted_even_when_reading_it_back_fails(tmp_path: Path) -> None:
    """What was created goes whatever happens next, and the failure names no key."""
    site, said = _FakeC411(), []
    site.read_error_for = "5000"

    assert _round_trip(site, tmp_path, said) == 1

    assert site.made("DELETE") == ["/api/user/drafts/5000"] and len(site.made("POST")) == 1
    assert KEY not in "\n".join(said)


def test_a_refused_copy_is_recorded_and_the_other_still_asked(tmp_path: Path) -> None:
    """R14: an incomplete draft the site refuses says why."""
    site, said = _FakeC411(), []
    site.create_status = 422

    assert _round_trip(site, tmp_path, said) == 0

    assert len(site.made("POST")) == 2 and site.made("DELETE") == []
    refused = _file(tmp_path, "drafts-bare-create.json")
    assert (refused["status"], refused["body"]["message"]) == (422, "category is required")


def test_a_copy_already_there_stops_the_round_trip(tmp_path: Path) -> None:
    """What an earlier run left is deleted on the site first."""
    site, said = _FakeC411(), []
    site.drafts["777"] = {"title": probe.COPY_TITLE}

    assert _round_trip(site, tmp_path, said) == 1

    assert site.made("POST") == [] and site.made("DELETE") == []


# ---------------------------------------------------------------------------
# Whatever ends a round trip once a creation may have left
# ---------------------------------------------------------------------------


def _breaking(site: _FakeC411, method: str, error: BaseException, *, times: int = 1, reaches: bool = True) -> None:
    """Makes the first requests of one method raise.

    Args:
        site: The stub.
        method: The HTTP method.
        error: What is raised.
        times: How many requests raise.
        reaches: The site did what was asked before the answer was lost.
    """
    original = site.request
    remaining = [times]

    def request(asked: str, url: str, **kwargs: Any) -> _Response:
        if asked != method or not remaining[0]:
            return original(asked, url, **kwargs)
        remaining[0] -= 1
        if reaches:
            original(asked, url, **kwargs)
        else:
            site.calls.append({"method": asked, "url": url, **kwargs})
        raise error

    site.request = request  # type: ignore[method-assign]


def _interrupted_round_trip(site: _FakeC411, out: Path, said: list[str]) -> int:
    """Runs a round trip that must not let an interruption through.

    Args:
        site: The stub.
        out: Where it writes.
        said: Where its lines go.

    Returns:
        The exit code.
    """
    try:
        return _round_trip(site, out, said)
    except KeyboardInterrupt:
        pytest.fail("the interruption left the probe")


def _asks_to_check(said: list[str]) -> bool:
    """Says whether the operator was told to look for the first copy on the site.

    Args:
        said: What the probe printed.

    Returns:
        ``True`` when a line does.
    """
    return any(line.startswith("CHECK THE SITE") and probe.COPY_TITLE in line for line in said)


@pytest.mark.parametrize("error", [TimeoutError("read timed out"), KeyboardInterrupt()])
def test_a_creation_with_no_answer_says_check_the_site(tmp_path: Path, error: BaseException) -> None:
    """The draft may be there and no id is held: said, nothing deleted, nothing more created."""
    site, said = _FakeC411(), []
    _breaking(site, "POST", error)

    assert _interrupted_round_trip(site, tmp_path, said) == 1

    assert _asks_to_check(said)
    assert len(site.made("POST")) == 1 and site.made("DELETE") == []
    assert (tmp_path / "drafts-copy-sent.json").exists() and (tmp_path / "drafts-list-before.json").exists()


def test_an_interruption_once_the_creation_answered_still_deletes_the_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """While its answer is being recorded: the id is held."""
    site, said = _FakeC411(), []
    record = probe._Probe.record

    def interrupted(self: Any, name: str, *args: Any, **kwargs: Any) -> None:
        if name == "drafts-copy-create":
            raise KeyboardInterrupt
        record(self, name, *args, **kwargs)

    monkeypatch.setattr(probe._Probe, "record", interrupted)

    assert _interrupted_round_trip(site, tmp_path, said) == 1

    assert site.made("DELETE") == ["/api/user/drafts/5000"] and len(site.made("POST")) == 1
    assert set(site.drafts) == {HIS_ID}
    assert (tmp_path / "drafts-copy-delete.json").exists()


def test_an_interrupted_read_back_deletes_the_copy_and_writes_the_records(tmp_path: Path) -> None:
    """Ctrl-C between the creation and the deletion."""
    site, said = _FakeC411(), []
    original = site.request

    def request(method: str, url: str, **kwargs: Any) -> _Response:
        if method == "GET" and url.endswith("/drafts/5000"):
            raise KeyboardInterrupt
        return original(method, url, **kwargs)

    site.request = request  # type: ignore[method-assign]

    assert _interrupted_round_trip(site, tmp_path, said) == 1

    assert site.made("DELETE") == ["/api/user/drafts/5000"] and set(site.drafts) == {HIS_ID}
    assert (tmp_path / "drafts-copy-create.json").exists() and (tmp_path / "drafts-copy-delete.json").exists()


def test_an_interrupted_deletion_is_asked_again(tmp_path: Path) -> None:
    """The request may never have left: the copy goes before the run stops."""
    site, said = _FakeC411(), []
    _breaking(site, "DELETE", KeyboardInterrupt(), reaches=False)

    assert _interrupted_round_trip(site, tmp_path, said) == 1

    assert site.made("DELETE") == ["/api/user/drafts/5000"] * 2 and set(site.drafts) == {HIS_ID}
    assert len(site.made("POST")) == 1 and (tmp_path / "drafts-copy-delete.json").exists()


def test_a_deletion_interrupted_twice_says_check_the_site(tmp_path: Path) -> None:
    """A second Ctrl-C ends it, and says what may be left."""
    site, said = _FakeC411(), []
    _breaking(site, "DELETE", KeyboardInterrupt(), times=2, reaches=False)

    assert _interrupted_round_trip(site, tmp_path, said) == 1

    assert _asks_to_check(said) and (tmp_path / "drafts-copy-create.json").exists()


def test_a_server_error_that_carries_an_id_is_not_deleted_by_it(tmp_path: Path) -> None:
    """Only a success says the id is the copy's own."""
    site, said = _FakeC411(), []
    original = site.request

    def request(method: str, url: str, **kwargs: Any) -> _Response:
        answer = original(method, url, **kwargs)
        return _Response(502, {"data": {"id": 5000}}) if method == "POST" else answer

    site.request = request  # type: ignore[method-assign]

    assert _round_trip(site, tmp_path, said) == 1

    assert _asks_to_check(said)
    assert site.made("DELETE") == [] and len(site.made("POST")) == 1


def test_a_refused_deletion_says_check_the_site_and_creates_nothing_more(tmp_path: Path) -> None:
    """The first copy is still there."""
    site, said = _FakeC411(), []
    original = site.request

    def request(method: str, url: str, **kwargs: Any) -> _Response:
        if method != "DELETE":
            return original(method, url, **kwargs)
        site.calls.append({"method": method, "url": url, **kwargs})
        return _Response(403, {"message": "no"})

    site.request = request  # type: ignore[method-assign]

    assert _round_trip(site, tmp_path, said) == 1

    assert _asks_to_check(said)
    assert len(site.made("DELETE")) == 1 and len(site.made("POST")) == 1
    assert _file(tmp_path, "drafts-copy-delete.json")["status"] == 403


def test_a_deletion_with_no_answer_says_check_the_site_and_creates_nothing_more(tmp_path: Path) -> None:
    """Whether it was done is unknown: it is not asked again, he looks."""
    site, said = _FakeC411(), []
    _breaking(site, "DELETE", TimeoutError("read timed out"), reaches=False)

    assert _round_trip(site, tmp_path, said) == 1

    assert _asks_to_check(said)
    assert len(site.made("DELETE")) == 1 and len(site.made("POST")) == 1
    assert (tmp_path / "drafts-copy-create.json").exists()


def test_output_that_breaks_never_stops_the_cleanup(tmp_path: Path) -> None:
    """A closed pipe or a gone terminal: the copies are still deleted."""
    site = _FakeC411()

    def broken(line: str) -> None:
        raise BrokenPipeError(line)

    assert probe.round_trip(ENV, session=site, out_dir=tmp_path, send=SEND, without=WITHOUT, say=broken) == 0

    assert set(site.drafts) == {HIS_ID} and len(site.made("DELETE")) == 2


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGHUP])
def test_a_termination_signal_ends_as_ctrl_c_does(tmp_path: Path, number: signal.Signals) -> None:
    """A killed process or a closed terminal deletes the copy too, and the handlers are put back."""
    env_file = tmp_path / ".env"
    env_file.write_text(f"C411_UPLOAD_API_KEY={KEY}\n", encoding="utf-8")
    site = _FakeC411()
    original = site.request

    def request(method: str, url: str, **kwargs: Any) -> _Response:
        if method == "GET" and url.endswith("/drafts/5000"):
            signal.raise_signal(number)
        return original(method, url, **kwargs)

    site.request = request  # type: ignore[method-assign]

    def unhandled(*_args: Any) -> None:
        pytest.fail("the probe did not take the signal")

    before = signal.signal(number, unhandled)
    try:
        arguments = ["--env", str(env_file), "--out", str(tmp_path / "out"), "--round-trip"]
        arguments += ["--send", ",".join(SEND), "--without", ",".join(WITHOUT)]
        assert probe.main(arguments, session=site) == 1
        assert signal.getsignal(number) is unhandled
    finally:
        signal.signal(number, before)

    assert set(site.drafts) == {HIS_ID} and (tmp_path / "out" / "drafts-copy-delete.json").exists()


# ---------------------------------------------------------------------------
# The command line
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("content", [None, "C411_API_KEY=other\n"])
def test_the_key_comes_from_the_named_env_file_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], content: str | None
) -> None:
    """No file, or no upload key in it: no request, whatever the process's environment holds."""
    monkeypatch.setenv("C411_UPLOAD_API_KEY", KEY)
    env_file = tmp_path / ".env"
    if content is not None:
        env_file.write_text(content, encoding="utf-8")
    site = _FakeC411()

    assert probe.main(["--env", str(env_file), "--read", "--out", str(tmp_path / "out")], session=site) == 1

    assert site.calls == [] and KEY not in capsys.readouterr().err


def test_the_command_line_runs_both_modes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """``--read``, then ``--round-trip`` with its names; the key is printed by neither."""
    env_file = tmp_path / ".env"
    env_file.write_text(f"C411_UPLOAD_API_KEY={KEY}\nC411_PASSKEY={PASSKEY}\n", encoding="utf-8")
    site = _FakeC411()
    out = tmp_path / "out"
    common = ["--env", str(env_file), "--out", str(out)]

    assert probe.main([*common, "--read"], session=site) == 0
    trip = [*common, "--round-trip", "--send", ",".join(SEND), "--without", ",".join(WITHOUT)]
    assert probe.main(trip, session=site) == 0

    printed = capsys.readouterr()
    _assert_nothing_private(out, [printed.out, printed.err])


@pytest.mark.parametrize("arguments", [["--round-trip"], ["--read", "--round-trip"], []])
def test_the_command_line_refuses_an_incomplete_request(tmp_path: Path, arguments: list[str]) -> None:
    """One mode, and a round trip names what it sends and leaves out."""
    site = _FakeC411()

    with pytest.raises(SystemExit):
        probe.main(["--env", str(tmp_path / ".env"), *arguments], session=site)

    assert site.calls == []
