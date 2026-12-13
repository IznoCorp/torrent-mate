"""The identity the served document publishes: which branch and commit this process runs.

The drawer's version block reads one JSON element of the document
(``webui/design/src/lib/served-identity.ts``); the design host writes it from its tree
(``webui/host_identity.py``), v1 from the stamp its deploy wrote. The preprod's stamp reads
``<branch> @ <commit>``; production's is the commit alone, and production deploys ``prod``
only. A process no deploy stamped publishes nothing, and the drawer says so.
"""

from __future__ import annotations

import json
import re
from typing import Final

from personalscraper.conf.environment import Environment

#: A commit as ``git rev-parse`` prints it, whole or shortened.
_COMMIT: Final = re.compile(r"[0-9a-f]{7,40}")

#: The length the commit is shown at.
_SHOWN: Final = 9


def identity_element(stamp: str, environment: str) -> bytes:
    """Write the element that publishes what a deploy stamped.

    Args:
        stamp: The commit the process booted with: ``<commit>``, ``<branch> @ <commit>`` or
            ``dev`` when nothing was stamped.
        environment: The process's environment.

    Returns:
        The element, empty when the stamp names no commit.
    """
    branch, separator, commit = stamp.rpartition(" @ ")
    if not _COMMIT.fullmatch(commit):
        return b""
    if not separator and environment == Environment.PROD.value:
        branch = Environment.PROD.value
    identity = {"branch": branch, "detached": not branch, "commit": commit[:_SHOWN], "dirty": False}
    # A git branch may hold ``<``, ``>`` and ``&``: escaped, they stay inside the element.
    payload = (
        json.dumps(identity, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    )
    return f'<script type="application/json" id="served-identity">{payload}</script>'.encode()


def publish_identity(document: bytes, element: bytes) -> bytes:
    """Put the element in a document's head.

    Args:
        document: The built document.
        element: :func:`identity_element`'s.

    Returns:
        The document with the element before ``</head>``; unchanged without a head or an element.
    """
    head, closing, rest = document.partition(b"</head>")
    if not element or not closing:
        return document
    return head + element + closing + rest
