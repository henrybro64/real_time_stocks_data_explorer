"""Step-level field reuse: carry every STEP_OUTPUT, gated per step (#394)."""

from __future__ import annotations

from dataclasses import asdict

from app.services.collector_deadline import CollectorDeadlineExceeded
from app.services.tw_research.first_pass import (
    CANONICAL_FIRST_PASS_FIELDS,
    COLLECTOR_DEADLINE_EXCEEDED_REASON,
    STEP_OUTPUTS,
    collect_first_pass_batch,
)
from tests.support import stock_record
from tests.unit.services.tw_research.test_first_pass_budget_circuit_348_349 import (
    _candles,
    _good_inst,
    _good_margin,
    _good_own,
    _key_stats,
)

_CAPT = "2024-06-27T00:00:00Z"


def _stock_loader(stock_id: str):
    return stock_record(
        stock_id,
        market="TW",
        symbol=stock_id.split(":")[-1],
        name=stock_id,
        name_zh_tw=stock_id,
        exchange="TWSE",
        currency="TWD",
        timezone="Asia/Taipei",
    )


def _field(
    name: str,
    *,
    status: str = "ok",
    source: str = "fixture",
    reason: str | None = None,
    value=None,
    freshness_class: str = "quote_or_eod_day",
) -> dict:
    return {
        "field": name,
        "status": status,
        "source": source,
        "source_as_of": "2024-06-24",
        "captured_at": _CAPT,
        "freshness_class": freshness_class,
        "reason": reason,
        "value": value,
    }


def _margin_ok_prior() -> dict:
    return {
        "margin": _field("margin", value={"balanceLots": 20.0}),
        "margin_utilization": _field(
            "margin_utilization",
            status="unavailable",
            source="fixture",
            reason="numerator_and_denominator_not_both_verified_in_margin_short_payload",
        ),
    }


def _valuation_ok_prior(*, pb_status: str = "ok", pb_reason: str | None = None) -> dict:
    return {
        "official_pe": _field(
            "official_pe",
            source="key_stats_service",
            value={"peRatio": 18.5, "peRatioType": "official_daily"},
        ),
        "official_pb": _field(
            "official_pb",
            status=pb_status,
            source="key_stats_service",
            reason=pb_reason,
            value={"pbRatio": 2.1} if pb_status == "ok" else None,
        ),
        "official_dividend_yield": _field(
            "official_dividend_yield",
            status="unavailable",
            source="key_stats_service",
            reason="official_yield_not_present_in_valuation_snapshot",
        ),
        "ttm_eps": _field(
            "ttm_eps",
            status="unavailable",
            source="key_stats_service",
            reason="ttm_eps_not_verified_for_taiwan_official_pe_path",
            freshness_class="earnings_quarterly",
        ),
        "peg": _field(
            "peg",
            status="unavailable",
            source="none",
            reason="verified_eps_growth_denominator_unavailable",
            freshness_class="earnings_quarterly",
        ),
    }


def test_step_outputs_map_gates_companions_per_step() -> None:
    assert STEP_OUTPUTS["margin"] == ("margin_utilization",)
    assert STEP_OUTPUTS["official_pe"] == (
        "official_pb",
        "official_dividend_yield",
        "ttm_eps",
        "peg",
    )
    assert STEP_OUTPUTS["institutional_5d"] == ()
    assert STEP_OUTPUTS["tdcc_holders_ge_400_lots"] == ()


def test_margin_reuse_carries_unavailable_margin_utilization() -> None:
    margin_calls = {"n": 0}

    def margin_loader(*_a, **_k):
        margin_calls["n"] += 1
        return _good_margin()

    prior = {
        **_margin_ok_prior(),
        "institutional_5d": _field("institutional_5d", value=[]),
        "tdcc_holders_ge_400_lots": _field(
            "tdcc_holders_ge_400_lots",
            freshness_class="tdcc_weekly",
            value={"percent": 40.0},
        ),
    }
    result = collect_first_pass_batch(
        ["TW:1536"],
        stock_loader=_stock_loader,
        candles_loader=lambda _s: _candles(),
        institutional_loader=lambda *_a, **_k: _good_inst(),
        margin_loader=margin_loader,
        ownership_loader=lambda *_a, **_k: _good_own(),
        key_stats_loader=_key_stats,
        previous_fields_by_stock={"TW:1536": prior},
        symbol_deadline_seconds=45.0,
        time_budget_seconds=90.0,
    )
    fields = result.records[0].fields
    assert margin_calls["n"] == 0
    assert fields["margin"].status == "ok"
    util = fields["margin_utilization"]
    assert util.status == "unavailable"
    assert (
        util.reason
        == "numerator_and_denominator_not_both_verified_in_margin_short_payload"
    )
    assert util.source == "fixture"
    assert util.source_as_of == "2024-06-24"
    assert util.captured_at == _CAPT


def test_official_pe_reuse_carries_all_valuation_outputs_unchanged() -> None:
    stats_calls = {"n": 0}

    def key_stats(_sid: str):
        stats_calls["n"] += 1
        return _key_stats(_sid)

    prior = {
        "institutional_5d": _field("institutional_5d", value=[]),
        **_margin_ok_prior(),
        "tdcc_holders_ge_400_lots": _field(
            "tdcc_holders_ge_400_lots",
            freshness_class="tdcc_weekly",
            value={"percent": 40.0},
        ),
        **_valuation_ok_prior(),
    }
    result = collect_first_pass_batch(
        ["TW:3008"],
        stock_loader=_stock_loader,
        candles_loader=lambda _s: _candles(),
        institutional_loader=lambda *_a, **_k: _good_inst(),
        margin_loader=lambda *_a, **_k: _good_margin(),
        ownership_loader=lambda *_a, **_k: _good_own(),
        key_stats_loader=key_stats,
        previous_fields_by_stock={"TW:3008": prior},
        symbol_deadline_seconds=45.0,
        time_budget_seconds=90.0,
    )
    fields = result.records[0].fields
    assert stats_calls["n"] == 0
    assert fields["official_pe"].status == "ok"
    assert fields["official_pb"].status == "ok"
    assert fields["official_pb"].value == {"pbRatio": 2.1}
    assert fields["official_dividend_yield"].status == "unavailable"
    assert (
        fields["official_dividend_yield"].reason
        == "official_yield_not_present_in_valuation_snapshot"
    )
    assert fields["ttm_eps"].status == "unavailable"
    assert fields["ttm_eps"].reason == "ttm_eps_not_verified_for_taiwan_official_pe_path"
    assert fields["ttm_eps"].source == "key_stats_service"
    assert fields["ttm_eps"].captured_at == _CAPT
    assert fields["peg"].status == "unavailable"
    assert fields["peg"].reason == "verified_eps_growth_denominator_unavailable"
    assert fields["peg"].captured_at == _CAPT


def test_valuation_reuse_carries_negative_eps_peg_byte_for_byte() -> None:
    """Negative EPS peg/ttm must not be replaced by the post-loop default (#394 F1)."""
    stats_calls = {"n": 0}

    def key_stats(_sid: str):
        stats_calls["n"] += 1
        raise AssertionError("valuation step must be reused")

    prior_ttm = _field(
        "ttm_eps",
        status="partial",
        source="key_stats_service",
        reason="negative_eps",
        value=-1.25,
        freshness_class="earnings_quarterly",
    )
    prior_peg = _field(
        "peg",
        status="unavailable",
        source="none",
        reason="peg_invalid_with_negative_eps",
        freshness_class="earnings_quarterly",
    )
    prior = {
        "institutional_5d": _field("institutional_5d", value=[]),
        **_margin_ok_prior(),
        "tdcc_holders_ge_400_lots": _field(
            "tdcc_holders_ge_400_lots",
            freshness_class="tdcc_weekly",
            value={"percent": 40.0},
        ),
        "official_pe": _field(
            "official_pe",
            source="key_stats_service",
            value={"peRatio": 18.5, "peRatioType": "official_daily"},
        ),
        "official_pb": _field(
            "official_pb",
            source="key_stats_service",
            value={"pbRatio": 2.1},
        ),
        "official_dividend_yield": _field(
            "official_dividend_yield",
            status="unavailable",
            source="key_stats_service",
            reason="official_yield_not_present_in_valuation_snapshot",
        ),
        "ttm_eps": prior_ttm,
        "peg": prior_peg,
    }
    result = collect_first_pass_batch(
        ["TW:3008"],
        stock_loader=_stock_loader,
        candles_loader=lambda _s: _candles(),
        institutional_loader=lambda *_a, **_k: _good_inst(),
        margin_loader=lambda *_a, **_k: _good_margin(),
        ownership_loader=lambda *_a, **_k: _good_own(),
        key_stats_loader=key_stats,
        previous_fields_by_stock={"TW:3008": prior},
        symbol_deadline_seconds=45.0,
        time_budget_seconds=90.0,
    )
    fields = result.records[0].fields
    assert stats_calls["n"] == 0
    for key, prior_raw in (("ttm_eps", prior_ttm), ("peg", prior_peg)):
        got = fields[key]
        assert got.status == prior_raw["status"]
        assert got.reason == prior_raw["reason"]
        assert got.captured_at == prior_raw["captured_at"]
        assert got.source_as_of == prior_raw["source_as_of"]
        assert got.source == prior_raw["source"]
        assert got.value == prior_raw["value"]


def test_retryable_sibling_reason_forces_step_rerun() -> None:
    stats_calls = {"n": 0}

    def key_stats(_sid: str):
        stats_calls["n"] += 1
        return {
            "peRatio": 19.0,
            "peRatioType": "official_daily",
            "peRatioSource": "TWSE official daily P/E",
            "valuationAsOf": "2024-06-27",
            "pbRatio": 2.2,
            "pbRatioType": "official_daily",
            "pbRatioSource": "TWSE official daily P/E",
            "dividendYieldPercent": 3.0,
            "dividendYieldType": "official_daily",
            "dividendYieldSource": "TWSE official daily P/E",
            "epsTtm": None,
        }

    prior = {
        "institutional_5d": _field("institutional_5d", value=[]),
        **_margin_ok_prior(),
        "tdcc_holders_ge_400_lots": _field(
            "tdcc_holders_ge_400_lots",
            freshness_class="tdcc_weekly",
            value={"percent": 40.0},
        ),
        **_valuation_ok_prior(
            pb_status="unavailable",
            pb_reason=COLLECTOR_DEADLINE_EXCEEDED_REASON,
        ),
    }
    result = collect_first_pass_batch(
        ["TW:2049"],
        stock_loader=_stock_loader,
        candles_loader=lambda _s: _candles(),
        institutional_loader=lambda *_a, **_k: _good_inst(),
        margin_loader=lambda *_a, **_k: _good_margin(),
        ownership_loader=lambda *_a, **_k: _good_own(),
        key_stats_loader=key_stats,
        previous_fields_by_stock={"TW:2049": prior},
        symbol_deadline_seconds=45.0,
        time_budget_seconds=90.0,
    )
    fields = result.records[0].fields
    assert stats_calls["n"] == 1
    assert fields["official_pe"].status == "ok"
    assert fields["official_pb"].status == "ok"
    assert fields["official_pb"].reason != COLLECTOR_DEADLINE_EXCEEDED_REASON


def test_missing_declared_output_forces_step_rerun() -> None:
    """Prior margin ok without margin_utilization must re-run the margin step."""
    margin_calls = {"n": 0}

    def margin_loader(*_a, **_k):
        margin_calls["n"] += 1
        return _good_margin()

    prior = {
        "institutional_5d": _field("institutional_5d", value=[]),
        "margin": _field("margin", value={"balanceLots": 20.0}),
        # margin_utilization deliberately absent (pre-#394 retry shape).
        "tdcc_holders_ge_400_lots": _field(
            "tdcc_holders_ge_400_lots",
            freshness_class="tdcc_weekly",
            value={"percent": 40.0},
        ),
    }
    result = collect_first_pass_batch(
        ["TW:6451"],
        stock_loader=_stock_loader,
        candles_loader=lambda _s: _candles(),
        institutional_loader=lambda *_a, **_k: _good_inst(),
        margin_loader=margin_loader,
        ownership_loader=lambda *_a, **_k: _good_own(),
        key_stats_loader=_key_stats,
        previous_fields_by_stock={"TW:6451": prior},
        symbol_deadline_seconds=45.0,
        time_budget_seconds=90.0,
    )
    assert margin_calls["n"] == 1
    util = result.records[0].fields["margin_utilization"]
    assert util.status == "unavailable"
    assert (
        util.reason
        == "numerator_and_denominator_not_both_verified_in_margin_short_payload"
    )


def test_missing_captured_at_on_output_forces_step_rerun() -> None:
    """Inventing captured_at is forbidden; incomplete companion forces re-run."""
    margin_calls = {"n": 0}

    def margin_loader(*_a, **_k):
        margin_calls["n"] += 1
        return _good_margin()

    util = _field(
        "margin_utilization",
        status="unavailable",
        source="fixture",
        reason="numerator_and_denominator_not_both_verified_in_margin_short_payload",
    )
    del util["captured_at"]
    prior = {
        "institutional_5d": _field("institutional_5d", value=[]),
        "margin": _field("margin", value={"balanceLots": 20.0}),
        "margin_utilization": util,
        "tdcc_holders_ge_400_lots": _field(
            "tdcc_holders_ge_400_lots",
            freshness_class="tdcc_weekly",
            value={"percent": 40.0},
        ),
    }
    result = collect_first_pass_batch(
        ["TW:2049"],
        stock_loader=_stock_loader,
        candles_loader=lambda _s: _candles(),
        institutional_loader=lambda *_a, **_k: _good_inst(),
        margin_loader=margin_loader,
        ownership_loader=lambda *_a, **_k: _good_own(),
        key_stats_loader=_key_stats,
        previous_fields_by_stock={"TW:2049": prior},
        symbol_deadline_seconds=45.0,
        time_budget_seconds=90.0,
    )
    assert margin_calls["n"] == 1
    assert result.records[0].fields["margin_utilization"].captured_at


def test_margin_reuse_does_not_attach_valuation_siblings_ungated() -> None:
    """Reusing margin must not copy prior official_pb; deadline PE mirrors siblings."""
    prior = {
        "institutional_5d": _field("institutional_5d", value=[]),
        **_margin_ok_prior(),
        "tdcc_holders_ge_400_lots": _field(
            "tdcc_holders_ge_400_lots",
            freshness_class="tdcc_weekly",
            value={"percent": 40.0},
        ),
        "official_pe": _field(
            "official_pe",
            source="key_stats_service",
            value={"peRatio": 18.5, "peRatioType": "official_daily"},
        ),
        "official_pb": _field(
            "official_pb",
            source="key_stats_service",
            value={"pbRatio": 2.1},
        ),
        # Intentionally omit yield/ttm so valuation cannot reuse (missing outputs).
    }
    margin_calls = {"n": 0}

    def margin_loader(*_a, **_k):
        margin_calls["n"] += 1
        return _good_margin()

    def key_stats(_sid: str):
        raise CollectorDeadlineExceeded("valuation timed out")

    result = collect_first_pass_batch(
        ["TW:3189"],
        stock_loader=_stock_loader,
        candles_loader=lambda _s: _candles(),
        institutional_loader=lambda *_a, **_k: _good_inst(),
        margin_loader=margin_loader,
        ownership_loader=lambda *_a, **_k: _good_own(),
        key_stats_loader=key_stats,
        previous_fields_by_stock={"TW:3189": prior},
        symbol_deadline_seconds=45.0,
        time_budget_seconds=90.0,
    )
    fields = result.records[0].fields
    assert margin_calls["n"] == 0
    assert fields["margin"].status == "ok"
    assert fields["official_pe"].status == "unavailable"
    assert fields["official_pe"].reason == COLLECTOR_DEADLINE_EXCEEDED_REASON
    # Must not keep the prior ok PB from margin's ungated sibling loop.
    assert fields["official_pb"].status == "unavailable"
    assert fields["official_pb"].reason == COLLECTOR_DEADLINE_EXCEEDED_REASON
    assert fields["official_pb"].value is None


def test_canonical_field_set_stable_across_retry_history() -> None:
    assert len(CANONICAL_FIRST_PASS_FIELDS) == 17

    single = collect_first_pass_batch(
        ["TW:2330"],
        stock_loader=_stock_loader,
        candles_loader=lambda _s: _candles(),
        institutional_loader=lambda *_a, **_k: _good_inst(),
        margin_loader=lambda *_a, **_k: _good_margin(),
        ownership_loader=lambda *_a, **_k: _good_own(),
        key_stats_loader=_key_stats,
        symbol_deadline_seconds=45.0,
        time_budget_seconds=90.0,
    )
    single_fields = single.records[0].fields
    assert set(single_fields) == CANONICAL_FIRST_PASS_FIELDS
    single_attempted = single.records[0].completeness["fieldsAttempted"]
    assert single_attempted == 17

    prior = {key: asdict(single_fields[key]) for key in single_fields}
    # Drop companions that pre-#394 retries lost, while keeping primary ok.
    del prior["margin_utilization"]
    del prior["ttm_eps"]

    retried = collect_first_pass_batch(
        ["TW:2330"],
        stock_loader=_stock_loader,
        candles_loader=lambda _s: _candles(),
        institutional_loader=lambda *_a, **_k: _good_inst(),
        margin_loader=lambda *_a, **_k: _good_margin(),
        ownership_loader=lambda *_a, **_k: _good_own(),
        key_stats_loader=_key_stats,
        previous_fields_by_stock={"TW:2330": prior},
        symbol_deadline_seconds=45.0,
        time_budget_seconds=90.0,
    )
    retried_fields = retried.records[0].fields
    assert set(retried_fields) == CANONICAL_FIRST_PASS_FIELDS
    assert retried.records[0].completeness["fieldsAttempted"] == single_attempted

    # Full-reuse path: complete prior where only institutional failed; margin +
    # valuation companions must stay byte-stable while the set stays canonical.
    full_prior = {key: asdict(single_fields[key]) for key in single_fields}
    full_prior["institutional_5d"] = _field(
        "institutional_5d",
        status="unavailable",
        source="tw_institutional_service",
        reason=COLLECTOR_DEADLINE_EXCEEDED_REASON,
    )
    prior_util = dict(full_prior["margin_utilization"])
    prior_ttm = dict(full_prior["ttm_eps"])
    prior_peg = dict(full_prior["peg"])
    margin_calls = {"n": 0}
    stats_calls = {"n": 0}

    def margin_loader(*_a, **_k):
        margin_calls["n"] += 1
        return _good_margin()

    def key_stats(_sid: str):
        stats_calls["n"] += 1
        return _key_stats(_sid)

    def inst_loader(*_a, **_k):
        return _good_inst()

    full_retry = collect_first_pass_batch(
        ["TW:2330"],
        stock_loader=_stock_loader,
        candles_loader=lambda _s: _candles(),
        institutional_loader=inst_loader,
        margin_loader=margin_loader,
        ownership_loader=lambda *_a, **_k: _good_own(),
        key_stats_loader=key_stats,
        previous_fields_by_stock={"TW:2330": full_prior},
        symbol_deadline_seconds=45.0,
        time_budget_seconds=90.0,
    )
    full_fields = full_retry.records[0].fields
    assert set(full_fields) == CANONICAL_FIRST_PASS_FIELDS
    assert full_retry.records[0].completeness["fieldsAttempted"] == single_attempted
    assert margin_calls["n"] == 0
    assert stats_calls["n"] == 0
    for key, prior_raw in (
        ("margin_utilization", prior_util),
        ("ttm_eps", prior_ttm),
        ("peg", prior_peg),
    ):
        got = full_fields[key]
        assert got.status == prior_raw["status"]
        assert got.reason == prior_raw["reason"]
        assert got.captured_at == prior_raw["captured_at"]
        assert got.source == prior_raw["source"]
        assert got.source_as_of == prior_raw["source_as_of"]
        assert got.value == prior_raw["value"]
