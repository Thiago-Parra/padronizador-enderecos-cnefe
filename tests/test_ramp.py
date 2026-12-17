from deployment.ramp import schedule, stop_reason


def test_schedule():
    events = list(schedule())
    assert len(events) == 5050
    assert events[:3] == [(1, 0), (2, 1), (2, 1.5)]
    assert events[-1] == (100, 99.99)
    for second in range(1, 101):
        assert sum(s == second and second - 1 <= t < second for s, t in events) == second


def test_stop_conditions():
    assert not stop_reason(199, [False] * 29, 14)
    assert stop_reason(200, [], 0)
    assert stop_reason(0, [], 15)
    assert stop_reason(1, [False] * 27 + [True] * 3, 0)
    assert not stop_reason(1, [False] * 26 + [True] * 4, 0)


def test_ten_errors_only():
    assert not stop_reason(250, [False] * 9, 20, errors=9, ten_errors=True)
    for errors in (10, 11):
        assert stop_reason(0, [], 0, errors=errors, ten_errors=True) == "10 erros acumulados"
