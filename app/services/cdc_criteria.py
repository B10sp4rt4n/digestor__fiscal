"""CDC read-only criteria. Does not authorize access or execute fiscal actions."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

CRITERIA = json.loads((Path(__file__).resolve().parents[2] / "config" / "cdc_criteria.json").read_text(encoding="utf-8"))


def fiscal_observation(value: Any) -> str:
    """Unknown, pending and stamped values never imply current fiscal validity."""
    normalized = value.strip().lower() if isinstance(value, str) else ""
    for code, definition in CRITERIA["fiscal_observations"].items():
        if normalized in definition["aliases"]:
            return code
    return "unknown"


def reconcile_fiscal_observations(*values: Any) -> dict:
    """Preserve a cancellation observation and flag only known opposing states.

    Callers must scope records to the same company and exact UUID before use.
    This result does not select the latest source or certify present SAT status.
    """
    states = [fiscal_observation(value) for value in values]
    cancelled = "cancelled" in states
    state = next((code for code in ("cancelled", "active", "not_located", "unavailable") if code in states), "unknown")
    return {"state": state, "label": CRITERIA["fiscal_observations"][state]["label"],
            "cancelled": cancelled, "review": cancelled and "active" in states}
