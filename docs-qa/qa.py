"""Document Q&A with citations: retrieval, grounded answer, source mapping."""
import math
import re
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from llm import ask  # noqa: E402

DOCS = Path(__file__).parent / "docs"
MIN_SCORE = 1.5  # ponytail: fixed BM25 cutoff; tune per corpus or switch to embeddings + reranker at scale
NOT_FOUND = "I couldn't find this in the documents."
STOP = set("a an the of to in on for and or is are be can do does i my you your it what how when with at by from".split())


@dataclass
class Chunk:
    file: str
    section: str
    text: str


def tokens(s: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9$]+", s.lower()) if t not in STOP]


def load_chunks(folder: Path = DOCS) -> list[Chunk]:
    chunks = []
    for f in sorted(folder.glob("*.md")):
        title, section = f.stem, ""
        for block in f.read_text().split("\n\n"):
            block = block.strip()
            if block.startswith("# "):
                title = block[2:].split("\n")[0]
            elif block.startswith("## "):
                head, _, body = block.partition("\n")
                section = head[3:]
                if body.strip():
                    chunks.append(Chunk(f"{f.name} ({title})", section, body.strip()))
            elif block:
                chunks.append(Chunk(f"{f.name} ({title})", section, block))
    return chunks


def search(question: str, chunks: list[Chunk], k: int = 4) -> list[tuple[float, Chunk]]:
    """BM25 over chunk text + section heading."""
    docs = [tokens(c.section + " " + c.text) for c in chunks]
    avg = sum(map(len, docs)) / len(docs)
    df = Counter(t for d in docs for t in set(d))
    n = len(docs)
    scored = []
    for c, d in zip(chunks, docs):
        tf = Counter(d)
        s = sum(
            math.log(1 + (n - df[q] + 0.5) / (df[q] + 0.5))
            * tf[q] * 2.2 / (tf[q] + 1.2 * (0.25 + 0.75 * len(d) / avg))
            for q in tokens(question) if q in tf
        )
        scored.append((s, c))
    scored.sort(key=lambda x: -x[0])
    return [x for x in scored[:k] if x[0] >= MIN_SCORE]


def cited_ids(answer: str, n_sources: int) -> list[int]:
    """Citation numbers used in the answer, in order, ignoring ones that don't exist."""
    seen = []
    for m in re.findall(r"\[(\d+)\]", answer):
        i = int(m)
        if 1 <= i <= n_sources and i not in seen:
            seen.append(i)
    return seen


def answer(question: str, chunks: list[Chunk] | None = None) -> dict:
    hits = search(question, chunks or load_chunks())
    if not hits:
        return {"answer": NOT_FOUND, "sources": []}
    sources = "\n\n".join(f"[{i}] {c.file} > {c.section}\n{c.text}" for i, (_, c) in enumerate(hits, 1))
    reply = ask(
        f"Sources:\n{sources}\n\nQuestion: {question}",
        system=(
            "Answer only from the numbered sources. After every sentence, cite the source numbers "
            "it came from, like [1] or [1][3]. Be concise and plain, no em dashes. If the sources don't answer the question, "
            f"reply exactly: {NOT_FOUND}"
        ),
    )
    ids = cited_ids(reply, len(hits))
    if NOT_FOUND in reply or not ids:
        return {"answer": NOT_FOUND, "sources": []}
    return {"answer": reply, "sources": [(i, hits[i - 1][1]) for i in ids]}


if __name__ == "__main__":
    # self-check for the non-LLM logic
    cs = load_chunks()
    assert len(cs) >= 15, len(cs)
    top = search("how long do refunds take", cs)
    assert top and top[0][1].section == "Refund timing", top[:1]
    assert search("quantum chromodynamics lattice", cs) == []
    assert cited_ids("Free over $75 [2]. Ships same day [1][2]. Bogus [9].", 3) == [2, 1]
    print("ok:", len(cs), "chunks")
