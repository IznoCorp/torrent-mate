"""What the application hands the programs it starts."""

from __future__ import annotations

import os
import subprocess
import sys


def test_a_child_never_inherits_pm2s_ipc_channel() -> None:
    """PM2 sets ``NODE_CHANNEL_FD=3``: a node or deno child takes it for its parent's channel and exits 1."""
    env = {**os.environ, "NODE_CHANNEL_FD": "3", "NODE_CHANNEL_SERIALIZATION_MODE": "json"}
    code = (
        "import subprocess, sys, personalscraper; "
        "subprocess.run([sys.executable, '-c', "
        "\"import os; print(sorted(k for k in os.environ if k.startswith('NODE_CHANNEL')))\"], check=True)"
    )

    done = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True, timeout=60)

    assert done.stdout.strip() == "[]"
