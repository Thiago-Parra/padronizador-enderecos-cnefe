"""Valida os critérios de desempenho sem chamar os provedores."""

import pytest

from deployment.benchmark import select_inputs, stop_reason, summarize
from deployment.lambda_report import parse_report, summarize_billing


def sample(status=200, valid=True):
    return {
        "status": status,
        "ok": status == 200 and valid,
        "ms": 500 if status == 200 else 20,
        "delay": 0,
        "path": "exato",
        "stages": {},
    }


def test_sustained_acceptance():
    ok, refused = sample(), sample(429)
    full = [ok] * 3000
    assert summarize(full, 5, 600, 600)["aceite"]
    assert not summarize(full[:-1], 5, 600, 600)["aceite"]
    assert not summarize([dict(ok, ms=1000.001)] * 3000, 5, 600, 600)["aceite"]
    assert summarize(full[:60], 5, 12, 12)["aceite"] is None
    # Um HTTP 200 sem candidatos também falha neste conjunto com correspondente conhecido.
    result = summarize(full[:2970] + [refused] * 29 + [sample(valid=False)], 5, 600, 600)
    assert not result["aceite"]
    assert result["taxa_falha"] == 0.01
    assert result["latencia_ms"]["todos"]["n"] == 2970
    assert result["latencia_ms"]["aproximado"] == {"n": 0}


def test_stop_conditions():
    ok, refused = sample(), sample(429)
    assert stop_reason([refused] * 4 + [ok]) is None
    assert stop_reason([ok] + [refused] * 5)
    assert stop_reason([ok, sample(500)] * 15)
    assert stop_reason([ok, refused] * 14 + [ok, ok]) is None


def test_workloads():
    national = select_inputs("national")
    assert len(national) == 54 and len({q["uf"] for q in national}) == 27
    assert all(q["max_correspondencias"] == 1 for q in national)
    assert len(select_inputs("sp")) == 2
    cache = select_inputs("cache")
    assert cache[::2] == cache[1::2]
    assert cache[0] == cache[-1]
    assert len({q["uf"] for q in cache}) == 5


def test_report_and_gross_price():
    report = parse_report(
        "REPORT RequestId: demo\tDuration: 1400.23 ms\tBilled Duration: 2000 ms\t"
        "Memory Size: 3072 MB\tMax Memory Used: 1789 MB\tInit Duration: 599.65 ms"
    )
    reports = {"a": dict(report, stream="s1")}
    rows = [dict(sample(), request_id="a", ms=2200), dict(sample(429), request_id="b")]
    result = summarize_billing(rows, reports)
    assert result["invocacoes"] == 1
    assert result["init_ms"]["p50"] == 599.65
    assert result["cliente_com_init_ms"]["p95"] == 2200
    assert result["gb_s"] == 6
    assert result["usd_bruto_por_mil"] == pytest.approx(0.1002)
    with pytest.raises(ValueError, match="REPORT"):
        summarize_billing(rows, {})
