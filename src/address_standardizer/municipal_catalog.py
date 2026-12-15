"""Catálogo compacto para pontuar logradouros antes de consultar o SQLite."""

import numpy as np

CATALOG_FILE = "municipal-streets.npz"
VECTORS_FILE = "municipal-vectors.npy"


class MunicipalCatalog:
    def __init__(self, path):
        # IDs e posições são pequenos e ficam residentes. Só os vetores são mapeados.
        with np.load(path / CATALOG_FILE) as data:
            self.ids = data["ids"]
            self.lexical_positions = data["lexical_positions"]
            codes = data["codes"]
            offsets = data["offsets"]
        if (
            len(offsets) != len(codes) + 1
            or offsets[0] != 0
            or offsets[-1] != len(self.ids)
            or np.any(np.diff(offsets) <= 0)
            or len(self.lexical_positions) != len(self.ids)
            or len(set(codes)) != len(codes)
        ):
            raise ValueError("Catálogo municipal inválido")
        self.blocks = {
            str(code): slice(int(start), int(end))
            for code, start, end in zip(codes, offsets[:-1], offsets[1:], strict=True)
        }
        self.vectors = np.load(path / VECTORS_FILE, mmap_mode="r")
        if self.vectors.ndim != 2 or len(self.vectors) != len(self.ids):
            raise ValueError("Vetores incompatíveis com o catálogo municipal")
