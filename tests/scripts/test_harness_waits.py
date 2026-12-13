"""A harness wait waits: no rule hands `wait_for_function` an asynchronous predicate.

WHAT IT PAYS FOR. The driver ends the wait on the first truthy value its predicate returns, and a
promise is truthy before it settles: `wait_for_function` over `getRegistration().then(...)` returns
at once, `false` included. A rule then reloaded a page while its service worker was still
installing, and the page was never controlled — on a slow runner only, with a timeout naming the
NEXT wait.

WHAT MAKES IT NON-VACUOUS. Every module of the harness is read with `ast`, and the floor on the
waits found refuses a reader that has stopped seeing them.
"""

from __future__ import annotations

import ast
import re

from _repo_paths import HARNESS

#: What makes a predicate's value a promise.
ASYNCHRONOUS = re.compile(r"\.then\(|\basync\b|\bawait\b")


def test_no_rule_waits_on_a_promise() -> None:
    """An asynchronous condition is awaited by `evaluate`, never by `wait_for_function`."""
    waiting_on_a_promise = []
    read = 0
    for path in sorted(HARNESS.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not (isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "wait_for_function"):
                continue
            read += 1
            if node.args and ASYNCHRONOUS.search(ast.unparse(node.args[0])):
                waiting_on_a_promise.append(f"{path.name}:{node.lineno}")

    assert read >= 30, f"only {read} waits read in the harness — the reader has stopped seeing them"
    assert waiting_on_a_promise == [], "these waits end before their condition holds: " + ", ".join(
        waiting_on_a_promise
    )
