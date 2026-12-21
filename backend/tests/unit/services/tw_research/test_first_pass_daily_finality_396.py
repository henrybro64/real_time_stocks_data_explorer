"""Research first pass uses FINAL institutional / margin days only (#396)."""

from __future__ import annotations

import pytest

from app.services.tw_research.first_pass import collect_first_pass_batch
from tests.unit.services.test_taiwan_daily_finality_reads import (
    AFTER_CUTOFF,
    BEFORE_CUTOFF,
    THURSDAY,
    THURSDAY_FINAL_FETCH,
    institutional_record,
    institutional_service,
    margin_record,
    margin_service,
    seeded_institutional_repo,
    seeded_margin_repo,
    tsmc,
)
from tests.unit.services.tw_research.test_first_pass_budget_circuit_348_349 import (
    _candles,
    _good_own,
    _key_stats,
)


@pytest.fixture(autouse=True)
def _no_holidays(monkeypatch):
    monkeypatch.setattr(
        "app.services.market_clock._tw_market_holidays",
        lambda year: frozenset(),
    )


def _collect(inst_repo, margin_repo, now):
    inst = institutional_service(inst_repo, now)
    margin = margin_service(margin_repo, now)
    result = collect_first_pass_batch(
        ["TW:2330"],
        stock_loader=lambda _sid: tsmc(),
        candles_loader=lambda _s: _candles(),
        institutional_loader=lambda sid, days: inst.get_institutional_investors(sid, days=days),
        margin_loader=lambda sid, days: margin.get_margin_short(sid, days=days),
        ownership_loader=lambda *_a, **_k: _good_own(),
        key_stats_loader=_key_stats,
        symbol_deadline_seconds=45.0,
        time_budget_seconds=90.0,
    )
    return result.records[0].fields


def test_first_pass_uses_previous_day_before_cutoff_and_day_t_after() -> None:
    inst_repo = seeded_institutional_repo()
    margin_repo = seeded_margin_repo()

    before = _collect(inst_repo, margin_repo, BEFORE_CUTOFF)

    assert before["institutional_5d"].source_as_of == "2026-07-08"
    assert before["margin"].source_as_of == "2026-07-08"
    assert before["institutional_5d"].value
    assert all(point["date"] != THURSDAY.isoformat() for point in before["institutional_5d"].value)
    assert before["margin"].value["balanceLots"] != pytest.approx(111.0)

    inst_repo.upsert_records(
        market="TWSE",
        source="TWSE T86 daily institutional data",
        records=[institutional_record(THURSDAY, 222_000)],
        fetched_at=THURSDAY_FINAL_FETCH,
    )
    margin_repo.upsert_records(
        market="TWSE",
        source="TWSE official margin data",
        records=[margin_record(THURSDAY, 222.0)],
        fetched_at=THURSDAY_FINAL_FETCH,
    )

    after = _collect(inst_repo, margin_repo, AFTER_CUTOFF)

    assert after["institutional_5d"].source_as_of == "2026-07-09"
    assert after["institutional_5d"].value[-1]["date"] == "2026-07-09"
    assert after["margin"].source_as_of == "2026-07-09"
    assert after["margin"].value["balanceLots"] == pytest.approx(222.0)
