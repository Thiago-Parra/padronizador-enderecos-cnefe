from __future__ import annotations

import csv
import io
import zipfile

import pytest

from address_standardizer.data import COLUMNS, prepare_reference
from address_standardizer.normalization import normalize
from address_standardizer.retrieval import build_indexes


@pytest.fixture(scope="session")
def reference(tmp_path_factory):
    root = tmp_path_factory.mktemp("referencia")
    (root / "DTB_2022").mkdir()
    municipalities = [
        {"codigo": c, "uf": uf, "nome": n, "chave": normalize(n)}
        for c, uf, n in (
            ("3502804", "SP", "Araçatuba"),
            ("3506508", "SP", "Birigui"),
            ("3509502", "SP", "Campinas"),
            ("3550308", "SP", "São Paulo"),
            ("3304557", "RJ", "Rio de Janeiro"),
        )
    ]
    rows = []
    for municipality_code in ("3502804", "3506508", "3509502"):
        for name, title, neighborhood, district, postcode in (
            ("BRASIL", "", "CENTRO", "05", "16010000"),
            ("BRASIL", "", "VILA NOVA", "10", "16020000"),
            ("JOAO SILVA", "DOUTOR", "CENTRO", "05", "16010001"),
            ("PROFESSORA MARIA", "", "CENTRO", "05", "16010002"),
            ("MARIA", "PROFESSORA", "CENTRO", "05", "16010002"),
            ("QUINZE DE NOVEMBRO", "", "CENTRO", "05", "16010003"),
            ("A-1", "", "CENTRO", "05", "16010004"),
            ("INEXISTENTE NA DTB", "", "CENTRO", "99", "16010005"),
        ):
            rows.append(
                dict(
                    zip(
                        COLUMNS,
                        [
                            "35",
                            municipality_code,
                            municipality_code + district,
                            municipality_code + district + "00",
                            postcode,
                            neighborhood,
                            "RUA",
                            title,
                            name,
                        ],
                    )
                )
            )
    # Variações de número/complemento precisam desaparecer na agregação.
    rows += [dict(rows[0]), dict(rows[0], CEP="16010009")]
    rows.append(dict(rows[0], NOM_SEGLOGR="", DSC_LOCALIDADE="DESCARTAR"))
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=COLUMNS + ["NUM_ENDERECO", "DSC_COMP_ELEM1"], delimiter=";")
    writer.writeheader()
    for i, row in enumerate(rows):
        writer.writerow({**row, "NUM_ENDERECO": str(i), "DSC_COMP_ELEM1": "APARTAMENTO"})
    with zipfile.ZipFile(root / "35_SP.zip", "w") as z:
        z.writestr("35_SP.csv", buffer.getvalue().encode("utf-8"))
    districts = {
        m["codigo"] + d: m["nome"] + ("" if d == "05" else " - Outro")
        for m in municipalities
        for d in ("05", "10")
    }
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("address_standardizer.data.load_dtb", lambda _: (municipalities, districts, {}))
        artifact_dir = root / "artifacts"
        prepare_reference(root, artifact_dir, ["3502804", "3506508", "3509502"], chunk_size=4)
    build_indexes(artifact_dir)
    return artifact_dir


@pytest.fixture(scope="session")
def engine(reference):
    from address_standardizer.search import SearchEngine

    return SearchEngine(reference)


@pytest.fixture
def client(engine):
    from fastapi.testclient import TestClient

    from address_standardizer.api import create_app

    with TestClient(create_app(engine)) as client:
        yield client
