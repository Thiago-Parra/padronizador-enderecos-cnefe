import copy
import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from address_standardizer.api import create_app
from address_standardizer.artifacts import INFERENCE_FILES, verify_manifest, write_manifest
from address_standardizer.runtime import RuntimeConfig


def test_cache_profiles(monkeypatch):
    monkeypatch.setenv("CNEFE_PROVIDER", "aws_lambda")
    assert RuntimeConfig.from_env() == RuntimeConfig("aws_lambda", True, 27, True)
    monkeypatch.setenv("CNEFE_CACHE_SIZE", "16")
    assert RuntimeConfig.from_env() == RuntimeConfig("aws_lambda", False, 16, True)
    monkeypatch.delenv("CNEFE_CACHE_SIZE")
    monkeypatch.setenv("CNEFE_PROVIDER", "huggingface")
    assert RuntimeConfig.from_env() == RuntimeConfig("huggingface", True, 27, True)
    monkeypatch.setenv("CNEFE_PRELOAD", "nope")
    with pytest.raises(ValueError):
        RuntimeConfig.from_env()


def test_lazy_profile(reference, monkeypatch, tmp_path):
    shutil.copytree(reference, tmp_path / "SP")
    monkeypatch.setenv("CNEFE_NATIONAL_ROOT", str(tmp_path))
    monkeypatch.setenv("CNEFE_CACHE_SIZE", "1")
    monkeypatch.setenv("CNEFE_PRELOAD", "false")
    with TestClient(create_app()) as client:
        assert client.get("/prontidao").json()["pre_carga"] is False
        assert client.app.state.engine.index_loads == 0
        result = client.post(
            "/v1/padronizar", json={"uf": "SP", "municipio": "Araçatuba", "logradouro": "RUA BARSIL"}
        )
        assert result.status_code == 200
        assert "carga_uf" in result.headers["Server-Timing"]
        assert client.app.state.engine.index_loads == 1
    monkeypatch.setenv("CNEFE_PROVIDER", "aws_lambda")
    with TestClient(create_app()) as client:
        assert client.get("/prontidao").status_code == 503


def test_compact_files_are_mandatory(tmp_path):
    for name in INFERENCE_FILES:
        (tmp_path / name).write_bytes(b"test")
    write_manifest(tmp_path)
    verify_manifest(tmp_path, inference_only=True)
    with pytest.raises(ValueError):
        verify_manifest(tmp_path)
    (tmp_path / "municipal-vectors.npy").write_bytes(b"alterado")
    with pytest.raises(ValueError):
        verify_manifest(tmp_path, inference_only=True)


@pytest.fixture
def ui(monkeypatch):
    # AppTest simula o registro de componentes v2 e não executa JavaScript.
    # Simulamos a seleção pelo navegador, mantendo a decodificação real.
    from types import SimpleNamespace

    import streamlit as st

    monkeypatch.setattr(
        st.components.v2, "component",
        lambda *args, **kwargs: lambda **options: SimpleNamespace(content=st.session_state.get("csv_test")),
    )
    st.cache_resource.clear()
    monkeypatch.syspath_prepend(str(Path("streamlit-ui").resolve()))
    monkeypatch.setenv("CNEFE_API_TOKEN", "token-somente-hf")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "TESTKEY")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test-secret")
    monkeypatch.setenv("CNEFE_AWS_API_URL", "https://test.lambda-url.us-east-1.on.aws")
    import providers

    return providers


def test_comparison(ui):
    item = {
        "id": "1",
        "resultado": {"candidatos": [{"score": 0.5}, {"score": 0.6}], "versoes": {"codigo": "a"}},
    }
    other = copy.deepcopy(item)
    other["resultado"]["versoes"]["codigo"] = "b"
    assert ui.compare([item], [other]) == (0.0, False)
    candidate = other["resultado"]["candidatos"][0]
    item["resultado"]["candidatos"][0]["probabilidade"] = 0.5
    candidate["probabilidade"] = 0.5000001
    assert 0 < ui.compare([item], [other])[0] < ui.SCORE_TOLERANCE
    candidate["probabilidade"] = 0.501
    assert ui.compare([item], [other])[0] > ui.SCORE_TOLERANCE
    other["resultado"]["candidatos"].reverse()
    assert ui.compare([item], [other]) == (float("inf"), False)
    assert ui.compare(item["resultado"], item["resultado"]) == (0.0, True)
    assert not ui.valid([], {"enderecos": [{"id": "1"}]})


def test_transport(ui, monkeypatch):
    pytest.importorskip("botocore.auth")
    requests = {}
    payload = {"logradouro": "São João"}

    def fake(url, **kwargs):
        requests[url] = kwargs
        response = ui.requests.Response()
        response.status_code = 429 if "lambda-url" in url else 200
        response.headers.update({"Retry-After": "30", "Server-Timing": "api;dur=10.28, fila;dur=1"})
        response._content = (
            b'{"situacao":"candidatos","numero_formatado":null,"candidatos":[],"avisos":[],"versoes":{}}'
        )
        return response

    monkeypatch.setattr(ui.requests, "post", fake)
    hf, aws = "https://hf.test", "https://test.lambda-url.us-east-1.on.aws"
    a, b = ui.consult({ui.HF: hf, ui.AWS: aws}, "/test", payload, {hf}, {})
    assert a.ok and not b.ok and b.wait == 30
    assert a.stages() == {"api": 10.28, "fila": 1}
    assert requests[hf + "/test"]["headers"]["Authorization"] == "Bearer token-somente-hf"
    signed = requests[aws + "/test"]
    assert signed["headers"]["Authorization"].startswith("AWS4-HMAC-SHA256")
    assert not signed["allow_redirects"] and json.loads(signed["data"]) == payload
    assert requests[hf + "/test"]["data"] == signed["data"]
    assert not ui.LAMBDA_URL.fullmatch(aws + ".invalid")


def test_storage_versions(ui):
    hf = {"versoes": {"tfidf": "memoria", "manifesto": "x", "encoder": "1"}}
    aws = {"versoes": {"tfidf": "municipal", "particao": "D", "manifesto": "y", "encoder": "1"}}
    rows, warnings = ui.version_differences(hf, aws)
    assert not warnings and len(rows) == 3
    aws["versoes"]["encoder"] = "2"
    rows, warnings = ui.version_differences(
        [{"id": "7", "resultado": aws}], [{"id": "7", "resultado": hf}]
    )
    assert warnings == ["encoder"] and rows[0]["ID"] == "7"
    changed = {"versoes": dict(hf["versoes"], manifesto="z")}
    assert ui.version_differences(hf, changed)[1] == ["manifesto"]
    rows, warnings = ui.version_differences(
        [{"id": "7", "resultado": changed}, {"id": "7", "resultado": hf}],
        [{"id": "7", "resultado": hf}, {"id": "7", "resultado": hf}],
    )
    assert warnings == ["manifesto"] and rows[0]["Linha"] == 1


def test_display_timings(ui):
    reply = ui.Reply(ui.HF, 246, 200, 1, {}, "api;dur=100")
    assert reply.display_timings() == {"api": 100, "sobrecarga": 146, "total": 246}
    assert ui.Reply(ui.HF, 246, 200, 1).display_timings() == {"total": 246}


def test_streamlit_comparison(ui, monkeypatch, client):
    testing = pytest.importorskip("streamlit.testing.v1")
    aws_versions = {"tfidf": "municipal", "particao": "D"}

    def fake(targets, endpoint, payload, *args):
        result = client.post(endpoint, json=payload)
        timings = ["fila;dur=0.1, api;dur=5.1", "carga_uf;dur=1, tfidf_municipal;dur=2, api;dur=8"]
        replies = [
            ui.Reply(label, 12, 200, 1, result.json(), timings[i]) for i, label in enumerate(targets)
        ]
        if isinstance(replies[0].body, dict):
            replies[0].body["versoes"].update(tfidf="memoria", particao="A")
            replies[1].body["versoes"].update(aws_versions)
        return replies

    monkeypatch.setenv("AWS_PROFILE", "cnefe")
    monkeypatch.delenv("SPACE_ID", raising=False)
    monkeypatch.setattr(ui, "consult", fake)
    app = testing.AppTest.from_file("streamlit-ui/app.py", default_timeout=20).run()
    app.radio[0].set_value(ui.BOTH).run()
    assert [field.label for field in app.text_input][-3:] == [
        "Complemento (opcional)", "Bairro (opcional)", "CEP (opcional)"
    ]
    app.text_input[2].set_value("Rua Barsil")
    app.button[0].click().run()
    assert not app.exception and len(app.subheader) == 2
    assert not any(
        node.label in ("Diferenças de armazenamento", "Detalhes das versões") for node in app.expander
    )
    assert not any("versão" in msg.value for msg in app.warning)
    timing = next(node.proto.body for node in app.get("html") if "Tempos por etapa" in node.proto.body)
    assert "<th>Etapa</th>" in timing
    assert 'aria-describedby="tempo-api"' in timing
    api, overhead, total = timing.split("<tr>")[-3:]
    assert "Processamento da API" in api and "<td>5.10</td><td>8.00</td>" in api
    assert "Sobrecarga de comunicação e infraestrutura" in overhead
    assert "<td>6.90</td><td>4.00</td>" in overhead
    assert "Tempo total da chamada" in total and "<td>12.00</td><td>12.00</td>" in total
    assert timing.index("tempo-carga_uf") < timing.index("tempo-tfidf_municipal")
    assert 'role="tooltip" id="tempo-api"' in timing
    assert "Tempo total dentro da API" in timing
    tables = [node.proto.body for node in app.get("html") if 'class="cnefe"' in node.proto.body]
    assert len(tables) == 2
    for table in tables:
        assert 'colspan="3">Logradouro' in table and "Título" in table
        assert table.index(">Bairro<") < table.index(">Município<") < table.index(">UF<")
        assert "Distrito" not in table and "Subdistrito" not in table
        assert 'class="extra" rowspan="2" scope="col">Baixa confiança' in table
        assert "Origem da Recuperação" in table and "Correspondência" in table
        assert table.index(">Número<") < table.index(">Complemento<") < table.index(">Bairro<")
        assert table.index("legenda") > table.index("</table>")
    assert any("equivalentes" in message.value for message in app.success)
    aws_versions["encoder"] = "outra-revisao"
    app.button[0].click().run()
    assert not app.exception and any("encoder" in msg.value for msg in app.warning)
    assert any(node.label == "Detalhes das versões" for node in app.expander)
    assert app.dataframe[0].value["Campo"].tolist() == ["encoder"]
    app.radio[1].set_value("Lote CSV").run()
    import base64

    app.session_state["csv_test"] = base64.b64encode(b"x" * 65537).decode()
    app.run()
    assert app.error and "64 KiB" in app.error[0].value
    raw = "id;uf;municipio;logradouro\n1;SP;Araçatuba;RUA BRASIL".encode("utf-8-sig")
    app.session_state["csv_test"] = base64.b64encode(raw).decode()
    app.run()
    assert any(f"{len(raw)} bytes" in caption.value for caption in app.caption)
    payload = {
        "enderecos": [
            {"id": "1", "endereco": {"uf": "SP", "municipio": "Araçatuba", "logradouro": "RUA BRASIL"}}
        ]
    }
    app.session_state["batch_rows"] = (
        (ui.HF, ui.AWS),
        fake([ui.HF, ui.AWS], "/v1/padronizar/lote", payload),
        payload,
    )
    app.run()
    assert not app.exception and len(app.get("download_button")) == 2
    monkeypatch.delenv("CNEFE_AWS_API_URL")
    app.run()
    assert not app.exception and len(app.radio) == 1


def test_streamlit_local_profile_only(ui, monkeypatch):
    testing = pytest.importorskip("streamlit.testing.v1")
    for key in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "SPACE_ID"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("AWS_PROFILE", "cnefe")
    app = testing.AppTest.from_file("streamlit-ui/app.py", default_timeout=20).run()
    assert not app.exception and app.radio[0].options == [ui.HF, ui.AWS, ui.BOTH]
    monkeypatch.setenv("SPACE_ID", "test/ui")
    app.run()
    assert not app.exception and len(app.radio) == 1


def test_streamlit_snap_window(ui, monkeypatch):
    testing = pytest.importorskip("streamlit.testing.v1")
    monkeypatch.delenv("SPACE_ID", raising=False)
    monkeypatch.setenv("AWS_PROFILE", "cnefe")
    optimized = "https://optimized.lambda-url.us-east-2.on.aws"
    monkeypatch.setenv("CNEFE_SNAP_URL", optimized)
    monkeypatch.setenv("CNEFE_SNAP_UNTIL", "4102444800")
    app = testing.AppTest.from_file("streamlit-ui/app.py", default_timeout=20).run()
    app.radio[0].set_value(ui.AWS).run()
    seen = []

    def fake(targets, *args):
        seen.append(targets[ui.AWS])
        return []

    monkeypatch.setattr(ui, "consult", fake)
    app.text_input[2].set_value("Rua Brasil")
    app.button[0].click().run()
    monkeypatch.setenv("CNEFE_SNAP_UNTIL", "0")
    app.button[0].click().run()
    assert not app.exception
    assert seen == [optimized, "https://test.lambda-url.us-east-1.on.aws"]


def test_verified_image_checks_manifest_and_sizes(tmp_path, monkeypatch):
    from address_standardizer import runtime
    from address_standardizer.artifacts import sha256, write_json

    root = tmp_path / "package"
    state = root / "SP"
    state.mkdir(parents=True)
    for name in INFERENCE_FILES:
        (state / name).write_bytes(b"test")
    write_manifest(state)
    encoder = root / "encoder"
    encoder.mkdir()
    (encoder / "weights").write_bytes(b"test")
    monkeypatch.setattr(runtime, "UFS", {"SP"})
    lock = root / "release.json"
    write_json(
        lock,
        {
            "revision": "a",
            "states": {"SP": sha256(state / "manifest.json")},
            "encoder": {"weights": sha256(encoder / "weights")},
        },
    )
    marker = tmp_path / "verified.json"
    runtime.verify_image(root, lock, marker)
    sizes = json.loads(marker.read_text())["sizes"]
    assert runtime.check_release(root, lock, sizes) == "a"
    verify_manifest(state, inference_only=True, image_sizes=sizes["SP"])
    assert runtime.image_inventory(root, lock) is None
    (state / "reference.sqlite").write_bytes(b"abcd")
    with pytest.raises(ValueError):
        runtime.verify_image(root, lock, tmp_path / "invalid.json")
    (state / "reference.sqlite").write_bytes(b"truncado")
    with pytest.raises(ValueError):
        verify_manifest(state, inference_only=True, image_sizes=sizes["SP"])
    (encoder / "weights").write_bytes(b"")
    with pytest.raises(ValueError):
        runtime.check_release(root, lock, sizes)


def test_panel_protects_aws_and_comparison(ui, monkeypatch):
    import hashlib

    testing = pytest.importorskip("streamlit.testing.v1")
    monkeypatch.setenv("SPACE_ID", "test/ui")
    monkeypatch.setenv("CNEFE_JOBS_URL", "https://jobs.lambda-url.us-east-2.on.aws")
    monkeypatch.setenv("CNEFE_INVOKE_KEY_ID", "test")
    monkeypatch.setenv("CNEFE_INVOKE_SECRET", "test")
    monkeypatch.delenv("CNEFE_PANEL_HASH", raising=False)
    monkeypatch.setattr(ui, "consult", lambda *_: pytest.fail("Envio sem autorização"))
    app = testing.AppTest.from_file("streamlit-ui/app.py", default_timeout=20).run()
    assert len(app.radio) == 1
    salt = bytes(range(16))
    derived = hashlib.scrypt(b"test-only", salt=salt, n=2**14, r=8, p=1, dklen=32)
    monkeypatch.setenv("CNEFE_PANEL_HASH", salt.hex() + ":" + derived.hex())
    app.run()
    assert len(app.text_input) > 1
    app.radio[0].set_value(ui.AWS).run()
    assert len(app.text_input) == 1
    app.text_input[0].set_value("wrong")
    app.button[0].click().run()
    assert app.error and len(app.radio) == 1
    app.radio[0].set_value(ui.BOTH).run()
    app.text_input[0].set_value("test-only")
    app.button[0].click().run()
    assert not app.exception and len(app.radio) == 2
    assert "CSV assíncrono" not in app.radio[1].options
    app.radio[0].set_value(ui.AWS).run()
    app.radio[1].set_value("CSV assíncrono").run()
    assert not app.exception
    monkeypatch.setattr(ui, "job_request", lambda url, key, action: (
        {"url": "https://example.org/result.csv"} if action == "resultado" else
        {"job_id": "teste", "status": "concluido", "processados": 21, "total": 21, "falhas": 0}
    ))
    app.text_input[0].set_value("a" * 64)
    next(button for button in app.button if button.label == "Retomar").click().run()
    assert not app.exception and len(app.get("link_button")) == 1
    app.button[0].click().run()
    assert "job_key" not in app.session_state
    assert len(app.radio) == 1 and len(app.text_input) == 1


def test_municipal_finalists(tmp_path):
    import sqlite3
    from contextlib import closing

    import numpy as np

    from address_standardizer.street_records import read_records, write_records

    ids = np.array([b"b", b"a"])
    path = tmp_path / "streets.bin"
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE logradouros(id,codigo_municipio,tipo,titulo,nome,texto,chave)")
        db.executemany(
            "INSERT INTO logradouros VALUES (?,?,?,?,?,?,?)",
            [
                ("a", "3502804", "RUA", "", "SÃO", "RUA SÃO", "RUA SAO"),
                ("b", "3502804", "RUA", "DR.", "JOÃO", "RUA DR. JOÃO", "RUA DR. JOAO"),
            ],
        )
        write_records(path, db, "3502804", ids)
    rows = read_records(path, "3502804", ids, np.array([1, 0]))
    assert [row["nome"] for row in rows] == ["SÃO", "JOÃO"]
    with pytest.raises(ValueError, match="incompatível"):
        read_records(path, "3502804", ids[::-1], [0])
    path.write_bytes(path.read_bytes()[:-1])
    with pytest.raises(ValueError, match="Tamanho"):
        read_records(path, "3502804", ids, [0])
