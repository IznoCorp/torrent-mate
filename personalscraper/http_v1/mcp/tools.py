"""The tools, built from the contract: one per operation of ``contract/openapi.json``.

Nothing is described twice: a tool's name is its ``operationId``, its words and input schema are
the contract's, and a call is the operation's own request. What is closed to an assistant is
``assistant_scope.CLOSED_OPERATIONS``.
"""

from __future__ import annotations

import functools
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

from personalscraper.http_v1.assistant_scope import CLOSED_OPERATIONS

#: The contract of the checkout the process runs from.
CONTRACT_PATH: Final = Path(__file__).resolve().parents[3] / "contract" / "openapi.json"

#: The argument a write takes to be safely sent again.
IDEMPOTENCY_ARGUMENT: Final = "idempotencyKey"

#: The argument a destructive tool takes: the names of what it destroys.
CONFIRM_ARGUMENT: Final = "confirm"

_METHODS: Final = ("get", "post", "put", "patch", "delete")
_IDEMPOTENCY_PARAMETER: Final = "#/components/parameters/IdempotencyKey"
#: The maquette's own data dial, which v1 ignores.
_IGNORED_PARAMETERS: Final = frozenset({"scenario"})
_DESCRIPTION_MAX: Final = 500
_PARAMETER_MAX: Final = 240
_SCHEMA_REF: Final = "#/components/schemas/"


@dataclass(frozen=True)
class Tool:
    """One operation as a tool.

    Attributes:
        name: The ``operationId``.
        method: The HTTP method, upper case.
        path: The operation's path template.
        path_arguments: The arguments that fill the path.
        query_arguments: The arguments sent in the query.
        body_arguments: The arguments sent as the body's properties; ``None`` when the body travels
            whole under ``body``.
        has_body: Whether the operation takes a body.
        definition: What ``tools/list`` answers for it.
    """

    name: str
    method: str
    path: str
    path_arguments: tuple[str, ...]
    query_arguments: tuple[str, ...]
    body_arguments: tuple[str, ...] | None
    has_body: bool
    definition: Mapping[str, Any]

    @property
    def read_only(self) -> bool:
        """Whether the operation only reads."""
        return self.method == "GET"


def _short(text: str, limit: int) -> str:
    """The first paragraph of a text, cut at a sentence when it is long.

    Args:
        text: The contract's words.
        limit: The most characters kept.

    Returns:
        The short text.
    """
    text = text.strip().split("\n\n")[0].strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = cut.rfind(". ")
    return cut[: end + 1] if end > limit // 3 else cut.rsplit(" ", 1)[0] + "…"


def _schema(node: Any, components: Mapping[str, Any], definitions: dict[str, Any]) -> Any:
    """A contract schema made self-contained: its references move under ``$defs``.

    Args:
        node: A schema, or part of one.
        components: The contract's ``components.schemas``.
        definitions: Filled with every schema referred to.

    Returns:
        The schema, ``x-`` keys dropped and long descriptions shortened.
    """
    if isinstance(node, list):
        return [_schema(item, components, definitions) for item in node]
    if not isinstance(node, dict):
        return node
    out: dict[str, Any] = {}
    for key, value in node.items():
        if key.startswith("x-"):
            continue
        if key == "$ref" and isinstance(value, str) and value.startswith(_SCHEMA_REF):
            name = value[len(_SCHEMA_REF) :]
            out[key] = f"#/$defs/{name}"
            if name not in definitions:
                definitions[name] = None  # a schema that refers to itself is met once
                definitions[name] = _schema(components[name], components, definitions)
        elif key == "description" and isinstance(value, str):
            out[key] = _short(value, _PARAMETER_MAX)
        elif key == "properties" and isinstance(value, dict):
            # The property names are the operation's own: one may be called ``description``.
            out[key] = {name: _schema(item, components, definitions) for name, item in value.items()}
        else:
            out[key] = _schema(value, components, definitions)
    return out


def _body_inputs(
    operation: Mapping[str, Any],
    components: Mapping[str, Any],
    definitions: dict[str, Any],
    properties: dict[str, Any],
    required: list[str],
) -> tuple[str, ...] | None:
    """Add the request body's arguments to a tool's schema.

    A plain object's members are arguments of their own; any other body, or one whose member
    bears the name of another argument, is the one argument ``body``.

    Args:
        operation: The contract's operation.
        components: The contract's ``components.schemas``.
        definitions: The schema's ``$defs``, completed.
        properties: The arguments so far, completed.
        required: The required ones so far, completed.

    Returns:
        The names that make up the body; ``None`` when there is no body or it is ``body``.
    """
    content = operation.get("requestBody", {}).get("content", {}).get("application/json")
    if content is None:
        return None
    body = content["schema"]
    if "$ref" in body:
        body = components[body["$ref"][len(_SCHEMA_REF) :]]
    flat = "properties" in body and not {"oneOf", "anyOf", "allOf"} & body.keys()
    if flat and not set(body["properties"]) & (set(properties) | {IDEMPOTENCY_ARGUMENT, CONFIRM_ARGUMENT}):
        properties.update(_schema({"properties": body["properties"]}, components, definitions)["properties"])
        required.extend(body.get("required", []))
        return tuple(body["properties"])
    properties["body"] = _schema(content["schema"], components, definitions)
    if operation["requestBody"].get("required"):
        required.append("body")
    return None


def _tool(method: str, path: str, operation: Mapping[str, Any], components: Mapping[str, Any]) -> Tool:
    """Build one operation's tool.

    Args:
        method: The HTTP method, lower case.
        path: The path template.
        operation: The contract's operation.
        components: The contract's ``components.schemas``.

    Returns:
        The tool.

    Raises:
        ValueError: Two of the operation's arguments carry one name.
    """
    name = operation["operationId"]
    definitions: dict[str, Any] = {}
    properties: dict[str, Any] = {}
    required: list[str] = []
    located: dict[str, list[str]] = {"path": [], "query": []}
    idempotent_key = False
    for parameter in operation.get("parameters", []):
        if parameter.get("$ref") == _IDEMPOTENCY_PARAMETER:
            idempotent_key = True
            continue
        if parameter["in"] not in located or parameter["name"] in _IGNORED_PARAMETERS:
            continue
        schema = _schema(parameter.get("schema", {}), components, definitions)
        if parameter.get("description"):
            schema = {**schema, "description": _short(parameter["description"], _PARAMETER_MAX)}
        properties[parameter["name"]] = schema
        located[parameter["in"]].append(parameter["name"])
        if parameter.get("required"):
            required.append(parameter["name"])
    body_arguments = _body_inputs(operation, components, definitions, properties, required)
    has_body = "application/json" in operation.get("requestBody", {}).get("content", {})
    if idempotent_key and method != "get":
        properties[IDEMPOTENCY_ARGUMENT] = {
            "type": "string",
            "description": "Names this write: sent again with the same arguments, it is applied once.",
        }
    if name in CONFIRMED:
        properties[CONFIRM_ARGUMENT] = {
            "type": "array",
            "items": {"type": "string"},
            "description": "The exact names of what this acts on. Left out, nothing is done and they are answered.",
        }
    schema_out: dict[str, Any] = {"type": "object", "properties": properties, "additionalProperties": False}
    if required:
        schema_out["required"] = required
    if definitions:
        schema_out["$defs"] = definitions
    summary = operation.get("summary", name)
    described = _short(operation.get("description", ""), _DESCRIPTION_MAX)
    topic = (operation.get("tags") or ["other"])[0]
    return Tool(
        name=name,
        method=method.upper(),
        path=path,
        path_arguments=tuple(located["path"]),
        query_arguments=tuple(located["query"]),
        body_arguments=body_arguments,
        has_body=has_body,
        definition={
            "name": name,
            "title": f"{topic.capitalize()}: {summary}",
            "description": f"{summary}. {described}".strip() if described else f"{summary}.",
            "inputSchema": schema_out,
            "annotations": {
                "readOnlyHint": method == "get",
                "destructiveHint": name in CONFIRMED,
                "idempotentHint": method in ("get", "put", "delete"),
                "openWorldHint": False,
            },
        },
    )


#: The tools that publish, delete, replace or stop something: each asks for ``confirm``
#: (``confirm.py`` names what it acts on) and is annotated destructive.
CONFIRMED: Final = frozenset(
    {
        "abandonJourney",
        "answerJourneyAudio",
        "askReplacement",
        "cancelQueuedAct",
        "changeRemoteQueue",
        "commandRemote",
        "continueStagedMedia",
        "correctEpisode",
        "correctFolderIdentity",
        "cutCrossSeed",
        "deleteFollow",
        "deleteLibraryItems",
        "deleteQuarantined",
        "deleteStagedMedia",
        "discardCrossSeedDraft",
        "discardStagedMedia",
        "dismissEpisodeCorrection",
        "keepLibraryFolder",
        "killPipeline",
        "pausePipeline",
        "playOnDevice",
        "reassignRequester",
        "reclassifyStagedMedia",
        "reidentifyLibraryFolder",
        "removeDownload",
        "requeueJourney",
        "rescrapeJourney",
        "rescrapeMedia",
        "resolveDecision",
        "resolvePlexMatch",
        "restartWeb",
        "runMaintenanceAction",
        "runPipeline",
        "runRatioPass",
        "setAcquisitionPause",
        "setEpisodeAside",
        "setJourneyYear",
        "setWatcher",
        "settleCrossSeedUpload",
        "stopPlayback",
        "undoEpisodeCorrection",
        "unresolveDecision",
        "updateConfigurationFile",
        "updateFollow",
        "uploadCrossSeed",
        "writeCrossSeedExclusion",
    }
)

_OWN = "Moves the account's own view or preferences."
_ADDS = "Adds or changes what is wanted, and removes nothing."
_SUGGESTS = "About the suggestions, and undone by another call."
_READS = "Looks something up and applies nothing."
_ASKS = "Leaves the files as they are, or asks a question again."
_BACK = "Puts back what an earlier act moved or set aside."

#: The writes that ask for no ``confirm``, each with its reason. A test holds that every write is here or in
#: :data:`CONFIRMED`.
UNCONFIRMED: Final[Mapping[str, str]] = MappingProxyType(
    {
        "setOwnLanguage": _OWN,
        "updateNotificationPreference": _OWN,
        "markNoticesRead": _OWN,
        "dismissClosure": _OWN,
        "markBrokenObligationSeen": _OWN,
        "createFollow": _ADDS,
        "keepFollow": _ADDS,
        "restoreFollow": _ADDS,
        "searchForFollow": _ADDS,
        "grabForFollow": _ADDS,
        "grabSeasonForFollow": _ADDS,
        "takeRatioCandidate": _ADDS,
        "runDetection": _ADDS,
        "setAcquisitionProfile": _ADDS,
        "rejectSuggestion": _SUGGESTS,
        "undoSuggestionRejection": _SUGGESTS,
        "showOtherSuggestions": _SUGGESTS,
        "previewRanking": _READS,
        "searchForDecision": _READS,
        "searchCrossSeed": _READS,
        "dismissDecision": _ASKS,
        "reopenDecision": _ASKS,
        "enqueueForResolution": _ASKS,
        "resumePipeline": _BACK,
        "resumeSeason": _BACK,
        "restoreReclassifiedMedia": _BACK,
        "returnQuarantined": _BACK,
        "undoCrossSeedExclusion": _BACK,
        "acceptOffCatalogue": "Records a judgement on files, and moves none.",
    }
)


@functools.cache
def contract_tools() -> Mapping[str, Tool]:
    """Every tool, by name, in the contract's order grouped by topic.

    Returns:
        The tools.
    """
    document = json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))
    components = document["components"]["schemas"]
    topics = [tag["name"] for tag in document.get("tags", [])]
    found: list[tuple[int, Tool]] = []
    for path, item in document["paths"].items():
        for method in _METHODS:
            operation = item.get(method)
            if operation is None or operation["operationId"] in CLOSED_OPERATIONS:
                continue
            tag = (operation.get("tags") or [""])[0]
            rank = topics.index(tag) if tag in topics else len(topics)
            found.append((rank, _tool(method, path, operation, components)))
    return {tool.name: tool for _, tool in sorted(found, key=lambda pair: pair[0])}


def is_tool_name(name: str) -> bool:
    """Whether a name may be a tool's, safe to log.

    Args:
        name: The name.

    Returns:
        True for a short identifier.
    """
    return re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", name) is not None
