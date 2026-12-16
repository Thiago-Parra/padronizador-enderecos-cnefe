import csv
import hashlib
import io
import time
from decimal import Decimal
from unittest.mock import Mock

import pytest

from deployment.sqs import jobs


def test_csv():
    header = "id;uf;municipio;logradouro\n"
    line = "001;SP;Araçatuba;Rua Brasil\n"
    assert jobs.parse_csv((header + line).encode("utf-8-sig"))[0]["id"] == "001"
    with pytest.raises(ValueError):
        jobs.parse_csv((header + line * 2).encode())
    with pytest.raises(ValueError):
        jobs.parse_csv(header.encode())
    data = jobs.export(
        [
            {"id": "=1", "erro": "inválido"},
            {
                "id": "002",
                "resultado": {"situacao": "candidatos", "candidatos": [{"uf": "SP"}, {"uf": "RJ"}]},
            },
        ]
    )
    rows = list(csv.DictReader(io.StringIO(data.decode("utf-8-sig")), delimiter=";"))
    assert [row["id"] for row in rows] == ["'=1", "002", "002"]


def test_download(monkeypatch):
    table, s3 = Mock(), Mock()
    monkeypatch.setattr(jobs, "resources", lambda: (table, s3, "bucket"))
    token = "a" * 64
    secret = hashlib.sha256(token.encode()).hexdigest()
    item = {"secret": secret, "status": "processando", "expires": Decimal(int(time.time()) + 3600)}
    table.get_item.return_value = {"Item": item}
    event = {
        "headers": {"x-job-key": token},
        "requestContext": {"http": {"method": "GET"}},
        "rawPath": "/v1/jobs/" + secret[:32] + "/resultado",
    }
    assert jobs.route(event)[0] == 409
    item["status"] = "concluido"
    assert jobs.route(event)[0] == 200
    assert s3.generate_presigned_url.call_args.kwargs["ExpiresIn"] == 300
    event["headers"]["x-job-key"] = "b" * 64
    assert jobs.route(event)[0] == 404
    event["headers"]["x-job-key"] = token
    item["expires"] = Decimal(0)
    assert jobs.route(event)[0] == 404
    assert s3.generate_presigned_url.call_count == 1
