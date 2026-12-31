"""Read by the interpreter of every child process a test starts, before its code: the guard goes on there too.

So does the test impact recorder, when the parent names it a log (`scripts/impact_recorder.py`).
"""

import os

if os.environ.get("TM_IMPACT_CHILD"):
    import runpy
    from pathlib import Path

    runpy.run_path(str(Path(__file__).resolve().parents[2] / "scripts" / "impact_recorder.py"))["start_child"]()

import stay_home_guard

if stay_home_guard.LEDGER in os.environ:
    stay_home_guard.install()
