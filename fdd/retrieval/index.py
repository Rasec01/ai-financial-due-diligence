"""
Vector retrieval over a filing.

Chunks are windows of consecutive lines on one page, so every retrieved chunk is
itself a citation (page + character span). Two retrievers are fused by reciprocal
rank: a dense-vector one (TF-IDF by default; any sentence-embedding model can be
plugged in through `Embedder`) and BM25 for exact financial terms and numbers.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Protocol

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer

from ..models import Citation, Document

TOKEN = re.compile(r"[a-z]+(?:'[a-z]+)?|\d+(?:[.,]\d+)*", re.I)
STOP = set("the of and a an to in for on by with as at from or is are was were be been this that these those our we its it".split())


@dataclass
class Chunk:
    id: str
    doc_id: str
    page: int
    start: int
    end: int
    text: str

    def citation(self) -> Citation:
        return Citation(doc_id=self.doc_id, page=self.page, start=self.start, end=self.end, quote=self.text)


def chunk_document(doc: Document, window: int = 8, stride: int = 4) -> list[Chunk]:
    chunks = []
    for p in doc.pages:
        lines = p.lines
        if not lines:
            continue
        for i in range(0, max(1, len(lines) - window + stride), stride):
            ls = lines[i:i + window]
            if not ls:
                break
            s, e = ls[0].start, ls[-1].end
            chunks.append(Chunk(f"{doc.id}:p{p.number}:{i}", doc.id, p.number, s, e, p.text[s:e]))
    return chunks


def tokens(text: str) -> list[str]:
    return [t.lower() for t in TOKEN.findall(text) if t.lower() not in STOP]


class Embedder(Protocol):
    def fit(self, texts: list[str]) -> None: ...
    def encode(self, texts: list[str]) -> np.ndarray: ...


class TfidfEmbedder:
    """Sparse TF-IDF vectors (word 1-2 grams), L2-normalised: cosine similarity is a dot product."""
    def __init__(self):
        self.vec = TfidfVectorizer(ngram_range=(1, 2), min_df=1, sublinear_tf=True, tokenizer=tokens,
                                   token_pattern=None, lowercase=False)

    def fit(self, texts):
        self.vec.fit(texts)

    def encode(self, texts):
        return self.vec.transform(texts)


class SentenceTransformerEmbedder:
    """Dense embeddings, if sentence-transformers and a model are available locally."""
    def __init__(self, model: str = "all-MiniLM-L6-v2"):
        from sentence_transformers import SentenceTransformer
        self.model = SentenceTransformer(model)

    def fit(self, texts):
        pass

    def encode(self, texts):
        return self.model.encode(texts, normalize_embeddings=True)


class BM25:
    def __init__(self, docs: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.docs, self.k1, self.b = docs, k1, b
        self.avg = sum(map(len, docs)) / max(len(docs), 1)
        df = Counter(t for d in docs for t in set(d))
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        self.tf = [Counter(d) for d in docs]

    def scores(self, q: list[str]) -> np.ndarray:
        out = np.zeros(len(self.docs))
        for i, (tf, d) in enumerate(zip(self.tf, self.docs)):
            norm = self.k1 * (1 - self.b + self.b * len(d) / self.avg)
            out[i] = sum(self.idf.get(t, 0) * tf[t] * (self.k1 + 1) / (tf[t] + norm) for t in q if t in tf)
        return out


class VectorIndex:
    def __init__(self, doc: Document, embedder: Embedder | None = None, window: int = 8, stride: int = 4):
        self.doc = doc
        self.chunks = chunk_document(doc, window, stride)
        texts = [c.text for c in self.chunks]
        self.embedder = embedder or TfidfEmbedder()
        self.embedder.fit(texts)
        self.matrix = self.embedder.encode(texts)
        self.bm25 = BM25([tokens(t) for t in texts])

    def search(self, query: str, k: int = 5, rrf_k: int = 60) -> list[tuple[Chunk, float]]:
        q = self.embedder.encode([query])
        dense = (self.matrix @ q.T)
        dense = np.asarray(dense.todense()).ravel() if hasattr(dense, "todense") else np.asarray(dense).ravel()
        sparse = self.bm25.scores(tokens(query))
        fused = np.zeros(len(self.chunks))
        for scores in (dense, sparse):
            order = np.argsort(-scores)
            for rank, i in enumerate(order[:200]):
                fused[i] += 1 / (rrf_k + rank + 1)
        top = np.argsort(-fused)[:k]
        return [(self.chunks[i], float(fused[i])) for i in top]

    def search_pages(self, query: str, k: int = 5) -> list[tuple[int, float, Chunk]]:
        """Top-k distinct pages, each with its best chunk."""
        seen, out = set(), []
        for c, s in self.search(query, k=k * 8):
            if c.page not in seen:
                seen.add(c.page)
                out.append((c.page, s, c))
            if len(out) == k:
                break
        return out
