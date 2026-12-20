"""Local numeric stores. Imports are deferred until an explicit index or query."""

import json
from pathlib import Path
from typing import Protocol


class Backend(Protocol):
    name: str

    def build(self, path: Path, rows: list[dict]) -> None: ...
    def search(self, path: Path, vector: list[float], limit: int) -> list[tuple[str, float]]: ...


class Flat:
    name = "flat"

    def build(self, path, rows):
        (path / "vectors.json").write_text(json.dumps(rows))

    def search(self, path, vector, limit):
        rows = json.loads((path / "vectors.json").read_text())
        return sorted(
            ((r["id"], sum(a * b for a, b in zip(r["vector"], vector, strict=True))) for r in rows),
            key=lambda x: -x[1],
        )[:limit]


class Lance:
    name = "lancedb"

    def build(self, path, rows):
        import lancedb

        lancedb.connect(str(path)).create_table("memories", data=rows)

    def search(self, path, vector, limit):
        import lancedb

        table = lancedb.connect(str(path)).open_table("memories")
        rows = table.search(vector).distance_type("cosine").limit(limit).to_list()
        return [(r["id"], 1 - r["_distance"]) for r in rows if r["id"]]


class AgentVector(Lance):
    name = "agentvectordb"

    def build(self, path, rows):
        import contextlib
        import sys

        from agentvectordb import AgentVectorDBStore

        with contextlib.redirect_stdout(sys.stderr):
            collection = AgentVectorDBStore(str(path)).get_or_create_collection(
                "memories", vector_dimension=len(rows[0]["vector"])
            )
            collection.add_batch([dict(r, content="") for r in rows])
            collection.table.delete("id = ''")


class Qdrant:
    name = "qdrant"

    def build(self, path, rows):
        from qdrant_client import QdrantClient, models

        db = QdrantClient(path=str(path))
        try:
            db.create_collection(
                "memories",
                vectors_config=models.VectorParams(
                    size=len(rows[0]["vector"]), distance=models.Distance.COSINE
                ),
            )
            db.upsert(
                "memories",
                points=[
                    models.PointStruct(id=i, vector=r["vector"], payload={"id": r["id"]})
                    for i, r in enumerate(rows)
                ],
            )
        finally:
            db.close()

    def search(self, path, vector, limit):
        from qdrant_client import QdrantClient

        db = QdrantClient(path=str(path))
        try:
            hits = db.query_points("memories", query=vector, limit=limit, with_payload=True)
            return [(p.payload["id"], p.score) for p in hits.points]
        finally:
            db.close()


class Chroma:
    name = "chroma"

    def client(self, path):
        import chromadb
        from chromadb.config import Settings

        return chromadb.PersistentClient(
            path=str(path), settings=Settings(anonymized_telemetry=False)
        )

    def build(self, path, rows):
        db = self.client(path)
        table = db.create_collection(
            "memories", embedding_function=None, metadata={"hnsw:space": "cosine"}
        )
        size = db.get_max_batch_size()
        for i in range(0, len(rows), size):
            batch = rows[i : i + size]
            table.add(ids=[r["id"] for r in batch], embeddings=[r["vector"] for r in batch])

    def search(self, path, vector, limit):
        table = self.client(path).get_collection("memories", embedding_function=None)
        hits = table.query(query_embeddings=[vector], n_results=limit, include=["distances"])
        return [
            (rid, 1 - distance)
            for rid, distance in zip(hits["ids"][0], hits["distances"][0], strict=True)
        ]


BACKENDS = {b.name: b for b in (Flat(), Lance(), AgentVector(), Qdrant(), Chroma())}
