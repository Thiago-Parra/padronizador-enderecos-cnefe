"""O ensaio não requer credenciais para testar o preparo e as métricas."""

import base64
import io
import json
from datetime import UTC, datetime
from unittest.mock import Mock

import pytest

from deployment.aws.snap_window import cutoff
from deployment.aws.snapstart import call, variant
from deployment.sqs import worker


def test_brasilia_window():
    assert cutoff("2026-12-20") == datetime(2026, 12, 21, 3, tzinfo=UTC)


def test_worker_cutoff(monkeypatch):
    monkeypatch.setenv("API", "original")
    monkeypatch.setenv("SNAP_API", "otimizada:live")
    monkeypatch.setenv("SNAP_UNTIL", "100")
    monkeypatch.setattr(worker.time, "time", lambda: 99)
    assert worker.api_target() == "otimizada:live"
    monkeypatch.setattr(worker.time, "time", lambda: 100)
    assert worker.api_target() == "original"


def test_variant_preserves_layers():
    spec = {
        "config": {"Env": ["AWS_LWA_ASYNC_INIT=true", "CNEFE_PRELOAD=true"], "Labels": {"test": "1"}},
        "rootfs": {"diff_ids": ["base", "dados"]},
    }
    blob = variant(json.dumps(spec))
    updated = json.loads(blob)
    assert updated["rootfs"] == spec["rootfs"]
    assert updated["config"]["Env"] == ["CNEFE_PRELOAD=true", "AWS_LWA_ASYNC_INIT=false"]
    assert updated["config"]["Labels"] == {"test": "1", "com.amazonaws.lambda.feature.snapstart": "Allow"}
    assert variant(blob) == blob


def test_restore_duration():
    client = Mock()
    rows = [{"resultado": {"situacao": "candidatos"}}]
    client.invoke.return_value = {
        "Payload": io.BytesIO(json.dumps({"statusCode": 200, "body": json.dumps(rows)}).encode()),
        "LogResult": base64.b64encode(b"REPORT Restore Duration: 312.5 ms Billed Duration: 50 ms"),
    }
    times, result = call(client, "test:1", {"enderecos": [{}]})
    assert times["Restore Duration"] == 312.5
    assert times["Billed Duration"] == 50
    assert result == rows


def test_failure_is_not_a_measurement():
    client = Mock()
    client.invoke.return_value = {"Payload": io.BytesIO(b'{"statusCode":503}'), "LogResult": ""}
    with pytest.raises(RuntimeError):
        call(client, "test:1", {"enderecos": [{}]})
