"""Blocos compactos de localizações em ordem de ID de logradouro."""

import json

import numpy as np

LOCATIONS_FILE = "street-locations.npz"
LOCATION_FIELDS = ("id", "codigo_distrito", "codigo_subdistrito", "distrito", "subdistrito", "bairro", "ceps")


class StreetLocations:
    def __init__(self, path):
        with np.load(path) as data:
            self.ids = data["ids"]
            self.offsets = data["offsets"]
            self.payload = data["payload"].tobytes()
        if (
            len(self.offsets) != len(self.ids) + 1
            or self.offsets[0] != 0
            or self.offsets[-1] != len(self.payload)
            or np.any(np.diff(self.offsets) <= 0)
            or np.any(self.ids[1:] <= self.ids[:-1])
        ):
            raise ValueError("Catálogo de localizações inválido")

    def load(self, street_ids):
        if not street_ids:
            return {}
        requested = np.asarray([identifier.encode("ascii") for identifier in street_ids])
        positions = np.searchsorted(self.ids, requested)
        if np.any(positions >= len(self.ids)) or np.any(self.ids[positions] != requested):
            raise ValueError("Logradouro ausente do catálogo de localizações")
        result = {}
        for identifier, position in zip(street_ids, positions, strict=True):
            start, end = self.offsets[position : position + 2]
            rows = json.loads(self.payload[start:end])
            result[identifier] = [
                {**dict(zip(LOCATION_FIELDS, row, strict=True)), "logradouro_id": identifier} for row in rows
            ]
        return result
