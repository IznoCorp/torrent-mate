"""Where the repository keeps the maquette and the contract, named once.

The guards under ``scripts/`` and the tests that read the maquette each used to
spell ``ROOT / "frontend" / "maquette"`` themselves, so moving the maquette meant
finding every copy. They import these constants instead, and a move edits this
file alone.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

MAQUETTE = ROOT / "webui"
DESIGN = MAQUETTE / "design"
DESIGN_SRC = DESIGN / "src"
CONTRACT_DIR = ROOT / "contract"
CONTRACT = CONTRACT_DIR / "openapi.json"
SERVED_CONTRACT = CONTRACT_DIR / "openapi.generated.json"
