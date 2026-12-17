"""Proteções das variantes de leitura, sem acesso à AWS."""

import io
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np

from deployment.aws.cache_app import Buffer, Cache, inventory


def test_cache_limit_and_reuse():
    cache = Cache(6)
    assert cache.get("a", lambda: b"abc") == b"abc"
    cache.get("b", lambda: b"xyz")
    assert cache.get("a", lambda: None) == b"abc"
    cache.get("c", lambda: b"123")
    assert list(cache.files) == ["a", "c"]
    assert cache.get("d", lambda: b"1234567") == b"1234567"
    assert cache.total == 6


def test_files_in_memory():
    buffer = io.BytesIO()
    np.save(buffer, np.arange(8))
    np.testing.assert_array_equal(np.load(Buffer(buffer.getvalue())), np.arange(8))
    assert Buffer(b"ruas").read_bytes() == b"ruas"


def test_size_order():
    sizes = {
        "SP": {"municipalities/1/a": 10, "municipalities/1/b": 8, "reference.sqlite": 500},
        "RJ": {"municipalities/2/a": 17},
    }
    assert inventory(sizes) == [(("SP", "1"), 18), (("RJ", "2"), 17)]


def test_encoder_reuse_is_limited_to_one_query(monkeypatch):
    from deployment.aws import cache_app

    encoder = SimpleNamespace(encode=Mock(return_value=[1]))
    engine = SimpleNamespace(recuperador=SimpleNamespace(encoder=encoder))

    def retrieve(engine, address):
        for _ in range(3):
            engine.recuperador.encoder.encode([address])

    storage = SimpleNamespace(retrieve_internal=retrieve, municipal_file=None)
    monkeypatch.setattr(cache_app, "MunicipalStorageEngine", storage)
    monkeypatch.setattr(cache_app, "app", Mock())
    monkeypatch.setattr(cache_app, "Path", Mock(return_value=Mock(read_bytes=lambda: b'{"sizes":{}}')))
    cache_app.install("G")
    for _ in range(2):
        storage.retrieve_internal(engine, "rua")
    assert encoder.encode.call_count == 2
