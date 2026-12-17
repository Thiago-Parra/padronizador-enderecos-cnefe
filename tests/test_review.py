import json
import sqlite3
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from address_standardizer.datasets import split
from address_standardizer.review import annotate, catalog, reviews


@pytest.fixture
def sample(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("artifacts/pilot").mkdir(parents=True)
    db = sqlite3.connect("artifacts/pilot/reference.sqlite")
    db.executescript("""
        CREATE TABLE logradouros(id, codigo_municipio, texto, chave);
        CREATE TABLE localizacoes(id, logradouro_id, bairro, distrito, subdistrito);
        CREATE TABLE ceps(localizacao_id, cep);
        INSERT INTO localizacoes VALUES ('a','r','Centro','',''), ('b','r','Vila','','');
    """)
    name = next(s for i in range(500) if split(s := f"RUA {i}") == "teste")
    db.execute("INSERT INTO logradouros VALUES ('r','3502804',?,?)", (name, name))
    db.commit()
    task = dict(
        id="m-3502804-001",
        entrada=dict(uf="SP", municipio="Araçatuba", logradouro=""),
        referencia_para_revisao=dict(logradouro=name, logradouro_id="r"),
        tipo_erro="a_definir_pelo_revisor",
        localizacoes_aceitaveis=[],
        logradouros_aceitaveis=[],
        observacoes="",
        revisado=False,
    )
    Path("data/manual-review").mkdir(parents=True)
    Path("data/manual-review/queries.jsonl").write_text(json.dumps(task), encoding="utf8")
    yield db, task
    db.close()


def test_review_guards(sample):
    db, task = sample
    entry = dict(task["entrada"], logradouro=task["referencia_para_revisao"]["logradouro"])
    assert set(catalog(db, task, "rua")) == {"a", "b"}
    for ids in ([], ["x"]):
        with pytest.raises(ValueError):
            annotate(db, task, entry, "exato", "Ana", "", ids, True)
    task["tipo_erro"] = "sem_correspondente"
    with pytest.raises(ValueError, match="existe"):
        annotate(db, task, entry, "sem_correspondente", "Ana", "Conferido", [], True)
    entry["logradouro"] = "VIA AUSENTE"
    result = annotate(db, task, entry, "sem_correspondente", "Ana", "Conferido", [], True)
    assert result["revisado"] and not result["logradouros_aceitaveis"]


def test_review_ui(sample):
    _, task = sample
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "scripts/review.py")).run()
    assert not app.exception
    key = task["id"]
    app.text_input(key="reviewer").set_value("Ana")
    app.text_input(key=f"logradouro-{key}").set_value("R. 01")
    app.text_input(key=f"kind-{key}").set_value("abreviação")
    app.multiselect[0].set_value(["a", "b"])
    app.checkbox[0].check()
    app.button[0].click().run()
    assert not app.exception and not app.error
    saved = reviews(next(Path("data/manual-review").glob("*.sqlite")))[key]
    assert saved["localizacoes_aceitaveis"] == ["a", "b"]
    assert saved["logradouros_aceitaveis"] == ["r"]
    app.radio[0].set_value("Revisadas").run()
    assert app.text_input(key=f"logradouro-{key}").value == "R. 01"
    assert not json.loads(Path("data/manual-review/queries.jsonl").read_text())["revisado"]
