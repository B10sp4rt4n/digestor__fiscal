"""Shared meanings and derived read fields without running fiscal actions."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services.cdc_criteria import fiscal_observation, reconcile_fiscal_observations
from app.services import billing_cancellations, production_cancellation

CASES = json.loads((Path(__file__).parent / "fixtures/cdc_criteria_cases.json").read_text())["cases"]


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["id"])
def test_shared_observations(case):
    result = reconcile_fiscal_observations(*case["values"])
    for key in ("state", "cancelled", "review"):
        assert result[key] == case[key]


@pytest.mark.parametrize("state,expected", [
    ("requested", "unknown"), ("processing", "unknown"), ("unknown", "unknown"),
    ("rejected", "unknown"), ("cancelled", "cancelled"),
])
def test_cancellation_views_preserve_internal_state_and_expose_observation(state, expected):
    sandbox = SimpleNamespace(status=state, intent=json.dumps({"reason": "03", "replacement_uuid": None}),
                              document_uuid="synthetic-uuid", idempotency_key="synthetic-key",
                              acknowledgement_xml=None, checked_at=None)
    production = {"state": state, "uuid": "synthetic-uuid", "ack": None, "sat_response": None}
    for result in (billing_cancellations.view(sandbox), production_cancellation.view(production)):
        assert result["status"] == state
        assert result["cdc_fiscal_observation"] == expected
        assert result["economic_payments_unchanged"] is True


def test_absent_cancellation_record_is_not_evidence_of_vigency():
    assert fiscal_observation("not_requested") == "unknown"
    for view in (billing_cancellations.view, production_cancellation.view):
        assert view(None)["status"] == "not_requested"
        assert view(None)["cdc_fiscal_observation"] == "unknown"
