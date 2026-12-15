"""Tempos acumulados da consulta, isolados por requisição."""

from contextlib import contextmanager
from contextvars import ContextVar
from time import perf_counter

request_timings: ContextVar[dict[str, float] | None] = ContextVar("request_timings", default=None)


def record_timing(name: str, started: float) -> None:
    timings = request_timings.get()
    if timings is not None:
        timings[name] = timings.get(name, 0.0) + (perf_counter() - started) * 1000


@contextmanager
def measure(name: str):
    started = perf_counter()
    try:
        yield
    finally:
        record_timing(name, started)
