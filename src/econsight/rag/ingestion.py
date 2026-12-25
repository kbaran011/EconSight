from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path

import chromadb
from sentence_transformers import SentenceTransformer

from econsight.config import get_logger
from econsight.db.connection import PROJECT_ROOT

logger = get_logger(__name__)

_METHODOLOGY_PATH = Path(__file__).parent / "methodology.md"
_CHROMA_PATH = str(PROJECT_ROOT / "models" / "chroma_db")
_MODEL_NAME = "all-MiniLM-L6-v2"


def collection_name() -> str:
    """Tied to the text, so editing the methodology always triggers a re-index."""
    return f"methodology_{hashlib.sha256(_METHODOLOGY_PATH.read_bytes()).hexdigest()[:12]}"


def parse_sections(markdown: str) -> list[dict[str, str]]:
    """One chunk per '## ' section."""
    chunks = []
    for section in markdown.split("\n## ")[1:]:
        title, _, text = section.partition("\n")
        chunks.append({"title": title.strip(), "text": text.strip()})
    return chunks


async def ingest_if_needed() -> None:
    client = chromadb.PersistentClient(path=_CHROMA_PATH)
    collection = client.get_or_create_collection(collection_name())

    if collection.count() > 0:
        logger.info("rag.already_ingested", count=collection.count())
        return

    chunks = parse_sections(_METHODOLOGY_PATH.read_text(encoding="utf-8"))
    model = await asyncio.to_thread(SentenceTransformer, _MODEL_NAME)

    # Titles carry most of the topic, so they are embedded along with the text.
    embeddings = await asyncio.to_thread(
        model.encode, [f"{c['title']}. {c['text']}" for c in chunks]
    )

    collection.add(
        documents=[c["text"] for c in chunks],
        embeddings=[e.tolist() for e in embeddings],
        metadatas=[{"title": c["title"]} for c in chunks],
        ids=[f"chunk_{i}" for i in range(len(chunks))],
    )
    logger.info("rag.ingested", chunks=len(chunks))
