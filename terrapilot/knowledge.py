"""Small retrieval layer (BM25) over module documentation and platform rules.

No vector database is needed for a few dozen documents; BM25 is fast, explainable and has
no external dependency. The interface (``search`` returning scored chunks) lets a vector
store replace it later without touching the agent.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

_TOKEN = re.compile(r"[a-z0-9_]+")
_STOP = {
    "a", "an", "the", "and", "or", "of", "to", "in", "for", "with", "is", "on", "it", "be", "by", "as",
    "le", "la", "les", "un", "une", "des", "de", "du", "et", "ou", "pour", "avec", "en", "je", "veux", "mon", "ma",
}
_SYNONYMS = {
    "vm": ["instance", "server"], "machine": ["instance"], "serveur": ["server", "instance"],
    "reseau": ["network", "vpc"], "réseau": ["network", "vpc"], "stockage": ["storage", "bucket"],
    "s3": ["bucket"], "chiffre": ["encryption"], "chiffré": ["encryption"], "prive": ["private"],
    "privé": ["private"], "publique": ["public"], "ip": ["public_ip"],
}


def tokenize(text: str) -> list[str]:
    tokens = [t for t in _TOKEN.findall(text.lower()) if t not in _STOP]
    expanded = list(tokens)
    for t in tokens:
        expanded.extend(_SYNONYMS.get(t, []))
    return expanded


@dataclass
class Chunk:
    source: str
    title: str
    text: str


@dataclass
class Hit:
    chunk: Chunk
    score: float


class KnowledgeBase:
    def __init__(self, chunks: list[Chunk], k1: float = 1.5, b: float = 0.75) -> None:
        self.chunks = chunks
        self.k1, self.b = k1, b
        self._docs = [tokenize(c.title + " " + c.text) for c in chunks]
        self._tf = [Counter(d) for d in self._docs]
        self._avgdl = sum(len(d) for d in self._docs) / max(len(self._docs), 1)
        df: Counter[str] = Counter()
        for d in self._docs:
            df.update(set(d))
        n = len(self._docs)
        self._idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    @classmethod
    def from_dirs(cls, modules_dir: Path, rules_dir: Path) -> KnowledgeBase:
        chunks: list[Chunk] = []
        for readme in sorted(Path(modules_dir).glob("*/README.md")):
            chunks.append(Chunk(source=f"module:{readme.parent.name}", title=readme.parent.name, text=readme.read_text(encoding="utf-8")))
        for rules in sorted(Path(rules_dir).glob("*.md")):
            for section in _split_numbered(rules.read_text(encoding="utf-8")):
                chunks.append(Chunk(source=f"rules:{rules.stem}", title=section[:60], text=section))
        return cls(chunks)

    def search(self, query: str, k: int = 5, source_prefix: str | None = None) -> list[Hit]:
        q = tokenize(query)
        hits = []
        for chunk, tf, doc in zip(self.chunks, self._tf, self._docs, strict=False):
            if source_prefix and not chunk.source.startswith(source_prefix):
                continue
            score = 0.0
            for term in q:
                if term not in tf:
                    continue
                freq = tf[term]
                denom = freq + self.k1 * (1 - self.b + self.b * len(doc) / self._avgdl)
                score += self._idf[term] * freq * (self.k1 + 1) / denom
            if score > 0:
                hits.append(Hit(chunk, round(score, 3)))
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:k]

    def all_rules(self) -> str:
        return "\n".join(c.text for c in self.chunks if c.source.startswith("rules:"))


def _split_numbered(text: str) -> list[str]:
    parts = re.split(r"\n(?=\d+\. )", text)
    return [p.strip() for p in parts if re.match(r"\d+\. ", p.strip())]
