"""One definition of verified analyzed evidence (#416)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services.tw_research.constants import HISTORY_BUDGET_EXHAUSTED_REASON
from app.services.tw_research.scan_results import (
    coverage_bucket,
    is_verified_analyzed_evidence,
    ledger_row_was_analyzed,
    monthly_computed_unverified,
    symbol_was_analyzed,
)

OK_PASS = {"quality": "ok", "passStatus": "pass"}


@pytest.mark.parametrize(
    ("readiness", "reason", "monthly", "daily", "expected", "bucket"),
    [
        ("processed", None, OK_PASS, None, True, "analyzed"),
        ("processed", None, {"quality": "stale", "passStatus": "fail"}, None, True, "analyzed"),
        ("processed", None, None, {"quality": "ok"}, True, "analyzed"),
        ("source_incomplete", None, OK_PASS, None, False, "insufficientHistory"),
        ("rejected", HISTORY_BUDGET_EXHAUSTED_REASON, OK_PASS, None, False, "insufficientHistory"),
        ("processed", None, {"quality": "insufficient_history"}, None, False, "insufficientHistory"),
        ("rejected", "symbol_error:Timeout", None, None, False, "failed"),
        ("processed", None, None, None, False, "insufficientHistory"),
    ],
)
def test_shared_definition_drives_every_view(
    readiness, reason, monthly, daily, expected, bucket
) -> None:
    record = SimpleNamespace(
        readiness=readiness, rejection_reason=reason, monthly=monthly, daily=daily
    )
    ledger_row = {
        "readiness": readiness,
        "rejectionReason": reason,
        "monthly": monthly,
        "daily": daily,
    }
    assert (
        is_verified_analyzed_evidence(
            readiness=readiness, rejection_reason=reason, monthly=monthly, daily=daily
        )
        is expected
    )
    assert symbol_was_analyzed(record) is expected
    assert ledger_row_was_analyzed(ledger_row) is expected
    assert coverage_bucket(record) == bucket


def test_monthly_computed_but_unverified_is_its_own_fact() -> None:
    assert monthly_computed_unverified(OK_PASS, analyzed=False) is True
    assert monthly_computed_unverified(OK_PASS, analyzed=True) is False
    assert monthly_computed_unverified({"quality": "insufficient_history"}, analyzed=False) is False
