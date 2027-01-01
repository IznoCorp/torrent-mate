"""Every read of the contract follows the server by itself, or says why not.

A read is kept for ever by the interface (``lib/query-client.ts``): one that no live rule refreshes stands as it was
when its screen opened, until the page is loaded again.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Final

from tests.http_v1.test_event_rights import _KEY_OPERATIONS, _live_rules

_ROOT: Final = Path(__file__).resolve().parents[2]
_CONTRACT: Final = _ROOT / "contract" / "openapi.json"
_SOURCES: Final = _ROOT / "webui" / "design" / "src"

#: The reads cached under another's key, which a rule of that key refreshes with it.
_UNDER: Final[dict[str, str]] = {
    "readRun": "readPipelineHistory",
    "readFollowCompleteness": "readFollows",
    "readFollowRuleMatches": "readFollowRules",
    "readRemoteResume": "readRemote",
}


def _contract_reads() -> dict[str, str]:
    """The contract's reads.

    Returns:
        Each GET's operation, by its address.
    """
    paths = json.loads(_CONTRACT.read_text(encoding="utf-8"))["paths"]
    return {f"/api/v1{path}": verbs["get"]["operationId"] for path, verbs in paths.items() if "get" in verbs}


def _exempted() -> dict[str, str]:
    """The reads declared without an event.

    Returns:
        Each one's reason, by its address; the constant a reason names is read as its name.
    """
    source = (_SOURCES / "lib" / "live-exemptions.ts").read_text(encoding="utf-8")
    return dict(re.findall(r'^  "(/api/v1/[^"]+)":\s*"?(.+?)"?,$', source, flags=re.MULTILINE))


def _refreshed() -> set[str]:
    """The operations a live rule refreshes.

    Returns:
        Them.
    """
    return {operation for rule in _live_rules() for one in rule.addresses for operation in _KEY_OPERATIONS[one]}


def test_every_read_has_a_live_rule_or_a_written_reason() -> None:
    """A read added with neither would be the screen a person has to reload."""
    refreshed = _refreshed()
    left = {
        address for address, operation in _contract_reads().items() if _UNDER.get(operation, operation) not in refreshed
    }

    assert left == set(_exempted())
    assert all(reason.strip() for reason in _exempted().values())


def _posted_alone() -> set[str]:
    """The addresses the contract only answers to a POST.

    Returns:
        Them.
    """
    paths = json.loads(_CONTRACT.read_text(encoding="utf-8"))["paths"]
    return {f"/api/v1{path}" for path, methods in paths.items() if "post" in methods and "get" not in methods}


def test_every_cached_address_is_one_the_rules_can_reach() -> None:
    """A read kept under an address no rule names is refreshed by none, whatever the rules say of its operation."""
    code = {
        path: re.sub(r"/\*[\s\S]*?\*/|^\s*//.*$", "", path.read_text(encoding="utf-8"), flags=re.MULTILINE)
        for path in sorted(_SOURCES.rglob("*.ts*"))
        if ".test." not in path.name and not {"mocks", "contract"} & set(path.relative_to(_SOURCES).parts)
    }
    constant = re.compile(r'const (\w+) = (?:\[\s*)?"(/api/v1/[^"]*)"')
    everywhere = {name: address for source in code.values() for name, address in constant.findall(source)}
    reachable = {address for rule in _live_rules() for address in rule.addresses} | set(_exempted())
    # An answer to something posted (the ranking tried before it is saved) stands for what was posted.
    reachable |= _posted_alone()
    unreached: set[str] = set()
    seen = 0
    for path, source in code.items():
        named = everywhere | dict(constant.findall(source))
        for first in re.findall(r'queryKey: (?:\[\s*)?("[^"]+"|\w+)', source):
            address = first.strip('"') if first.startswith('"') else named.get(first, "")
            if address.startswith("/api/v1/"):
                seen += 1
                if address not in reachable:
                    unreached.add(f"{path.relative_to(_SOURCES)}: {address}")

    assert seen > 40, "the reader finds the interface's keys"
    assert unreached == set()
