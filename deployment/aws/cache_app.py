"""Adaptador exclusivo das imagens experimentais. Não integra o servidor publicado."""

import hashlib
import io
import json
import os
from collections import OrderedDict
from pathlib import Path

import httpx

from address_standardizer.api import app
from address_standardizer.municipal_storage import MunicipalStorageEngine
from address_standardizer.timing import measure

MIB = 1024**2


def inventory(sizes):
    totals = {}
    for uf, files in sizes.items():
        for path, size in files.items():
            if path.startswith("municipalities/"):
                key = (uf, path.split("/")[1])
                totals[key] = totals.get(key, 0) + size
    return sorted(totals.items(), key=lambda item: (-item[1], item[0]))


class Buffer(io.BytesIO):
    def read_bytes(self):
        return self.getvalue()


class Cache:
    def __init__(self, limit):
        self.limit = limit
        self.total = 0
        self.files = OrderedDict()

    def get(self, key, load):
        if key in self.files:
            self.files.move_to_end(key)
            return self.files[key]
        data = load()
        if len(data) <= self.limit:
            while self.total + len(data) > self.limit:
                self.total -= len(self.files.popitem(last=False)[1])
            self.files[key] = data
            self.total += len(data)
        return data


def install(mode):
    original = MunicipalStorageEngine.municipal_file
    cache = Cache((260 if mode == "G" else 480) * MIB)
    folder = Path("/opt/national")
    sources = {}
    used = set()
    fetched = set()
    count = 0
    sizes = json.loads(Path("/home/app/verified-national.json").read_bytes())["sizes"]
    preload = {"C": 10, "D": 50, "G": 3}
    if mode in preload:
        for (uf, code), size in inventory(sizes)[: preload[mode]]:
            if cache.total + size > cache.limit:
                break
            for name in ("tfidf.npz", "embeddings.npy", "streets.bin"):
                path = folder / uf / "municipalities" / code / name
                cache.get((code, name), path.read_bytes)
            count += 1

    def municipal_file(engine, code, name):
        used.add(code)
        if mode == "A":
            return original(engine, code, name)

        def load():
            if mode != "E":
                return original(engine, code, name).read_bytes()
            # Apenas URLs temporárias da amostra privada enviadas pelo executor IAM.
            key = f"{code}/{name}"
            url = sources[key]
            parsed = httpx.URL(url)
            if parsed.scheme != "https" or not parsed.host.endswith(".amazonaws.com"):
                raise ValueError("Origem inválida")
            with measure("s3"):
                response = httpx.get(url, timeout=45)
                response.raise_for_status()
                data = response.content
            if hashlib.sha256(data).hexdigest() != engine.manifest["arquivos"]["municipalities/" + key]:
                raise ValueError("Hash divergente")
            fetched.add(key)
            return data

        return Buffer(cache.get((code, name), load))

    MunicipalStorageEngine.municipal_file = municipal_file
    if mode == "G":
        # A entrada do MiniLM para a rua independe da hipótese de município.
        # O motor nacional serializa as consultas. O cache só vive durante uma delas.
        retrieve = MunicipalStorageEngine.retrieve_internal

        def once(engine, address):
            encoder = engine.recuperador.encoder
            encode = encoder.encode
            memo = {}

            def cached(texts, **kwargs):
                key = (tuple(texts), tuple(sorted(kwargs.items())))
                if key not in memo:
                    memo[key] = encode(texts, **kwargs)
                return memo[key]

            encoder.encode = cached
            try:
                return retrieve(engine, address)
            finally:
                encoder.encode = encode

        MunicipalStorageEngine.retrieve_internal = once

    @app.middleware("http")
    async def report(request, call_next):
        used.clear()
        fetched.clear()
        if mode == "E" and request.url.path == "/cache-sources" and request.method == "POST":
            from fastapi.responses import JSONResponse

            sources.update(await request.json())
            return JSONResponse({"total": len(sources)})
        response = await call_next(request)
        response.headers["x-codes"] = ",".join(sorted(used))
        response.headers["x-loaded"] = str(count)
        response.headers["x-mib"] = str(round(cache.total / MIB, 2))
        response.headers["x-fetch"] = str(len(fetched))
        return response


if os.environ.get("CNEFE_CACHE_TRIAL"):
    install(os.environ["CNEFE_CACHE_TRIAL"])
