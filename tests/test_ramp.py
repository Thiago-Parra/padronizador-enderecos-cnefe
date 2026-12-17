import csv

from deployment.ramp import schedule, stop_reason
from deployment.ramp_summary import summarize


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


def test_repeat_summary_preserves_previous_runs(tmp_path):
    previous = tmp_path / "hf-repeat"
    previous.mkdir()
    (previous / "consultas.csv").write_text("original")
    for stem in ("hf", "lambda", "snapstart", "hf-repeat/hf", "snapstart-repeat/snapstart"):
        path = tmp_path / stem
        path.parent.mkdir(exist_ok=True)
        path.with_suffix(".json").write_text('{"enviadas":1}')
        path.with_suffix(".csv").write_text(
            "ambiente;id;segundo;rps_alvo;inicio_s;fim_s;atraso_ms;latencia_ms;valido;http;erro\n"
            f"{path.name};1;1;1;0;0.2;0;200;1;200;\n"
        )
    summarize(tmp_path)
    assert (previous / "consultas.csv").read_text() == "original"
    with (tmp_path / "snapstart-repeat/consultas.csv").open(encoding="utf-8-sig") as file:
        names = {row["ambiente"] for row in csv.DictReader(file, delimiter=";")}
    assert names == {"hf", "lambda", "snapstart", "hf_repeticao", "snapstart_repeticao"}
