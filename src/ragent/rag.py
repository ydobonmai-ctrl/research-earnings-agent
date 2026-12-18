"""하이브리드 검색: Chroma 벡터 검색 + BM25(문자 바이그램) → RRF 결합."""
from __future__ import annotations

import json
import math
import re
from collections import Counter

import chromadb

from . import llm
from .config import CHROMA_DIR, DATA, EMBED_MODEL, EMBED_PROVIDER
from .corpus import load_chunks

# 임베딩 방식마다 벡터 공간이 다르므로 컬렉션을 분리한다
COLLECTION = "filings" if EMBED_PROVIDER == "gemini" else "filings_" + re.sub(r"[^a-z0-9]", "_", EMBED_MODEL.split("/")[-1].lower())


def _tokens(s: str) -> list[str]:
    s = re.sub(r"\s+", " ", s.lower())
    words = re.findall(r"[a-z0-9]+|[가-힣]+", s)
    toks: list[str] = []
    for w in words:
        if re.match(r"[가-힣]", w) and len(w) > 1:
            toks += [w[i:i + 2] for i in range(len(w) - 1)]
        else:
            toks.append(w)
    return toks


class BM25:
    def __init__(self, docs: list[list[str]], k1: float = 1.4, b: float = 0.75):
        self.k1, self.b = k1, b
        self.docs = [Counter(d) for d in docs]
        self.len = [len(d) for d in docs]
        self.avg = sum(self.len) / max(len(docs), 1)
        df = Counter(t for d in self.docs for t in d)
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def scores(self, q: list[str], idx: list[int]) -> dict[int, float]:
        out = {}
        for i in idx:
            d, s = self.docs[i], 0.0
            for t in q:
                if t in d:
                    tf = d[t]
                    s += self.idf[t] * tf * (self.k1 + 1) / (tf + self.k1 * (1 - self.b + self.b * self.len[i] / self.avg))
            out[i] = s
        return out


class Retriever:
    def __init__(self):
        self.chunks = load_chunks()
        self.by_id = {c["id"]: i for i, c in enumerate(self.chunks)}
        self.bm25 = BM25([_tokens(c["section"] + " " + c["text"]) for c in self.chunks])
        self.col = chromadb.PersistentClient(path=str(CHROMA_DIR)).get_or_create_collection(
            COLLECTION, metadata={"hnsw:space": "cosine"})

    def index(self) -> int:
        have = set(self.col.get(include=[])["ids"])
        todo = [c for c in self.chunks if c["id"] not in have]
        step = 64 if EMBED_PROVIDER == "local" else 16
        for i in range(0, len(todo), step):
            b = todo[i:i + step]
            embs = llm.embed([f"{c['company']} {c['section']}\n{c['text']}" for c in b])
            self.col.add(ids=[c["id"] for c in b], embeddings=embs,
                         metadatas=[{k: c[k] for k in ("company", "report", "section", "rcept_no")} for c in b],
                         documents=[c["text"] for c in b])
        return len(todo)

    def search(self, query: str, company: str | None = None, k: int = 5) -> list[dict]:
        idx = [i for i, c in enumerate(self.chunks) if company is None or c["company"] == company]
        if not idx:
            return []
        bm = sorted(self.bm25.scores(_tokens(query), idx).items(), key=lambda x: -x[1])[:20]
        qv = _query_vec(query)
        if qv is None:  # 임베딩 한도 소진 등: 키워드(BM25) 검색만으로 계속
            vec = []
        else:
            res = self.col.query(query_embeddings=[qv], n_results=min(20, len(idx)),
                                 where={"company": company} if company else None)
            vec = [self.by_id[i] for i in res["ids"][0] if i in self.by_id]
        fused: dict[int, float] = {}
        for rank, (i, _) in enumerate(bm):
            fused[i] = fused.get(i, 0) + 1 / (60 + rank)
        for rank, i in enumerate(vec):
            fused[i] = fused.get(i, 0) + 1 / (60 + rank)
        # 사업보고서·분기보고서에 같은 문단이 반복되므로 본문이 같은 청크는 한 번만 낸다
        out, seen = [], set()
        for i, s in sorted(fused.items(), key=lambda x: -x[1]):
            key = re.sub(r"\s+", "", self.chunks[i]["text"])[:200]
            if key in seen:
                continue
            seen.add(key)
            out.append(dict(self.chunks[i], score=round(s, 4)))
            if len(out) == k:
                break
        return out


# 질의 임베딩 캐시: 같은 질의를 다시 임베딩하지 않아 재실행 시 API 한도를 쓰지 않는다
_QCACHE = DATA / f"query_embeddings_{COLLECTION}.json"
_qcache: dict | None = None
fallback_count = 0


def _query_vec(query: str) -> list[float] | None:
    global _qcache, fallback_count
    if _qcache is None:
        _qcache = json.loads(_QCACHE.read_text(encoding="utf-8")) if _QCACHE.exists() else {}
    if query in _qcache:
        return _qcache[query]
    try:
        v = llm.embed([query], task="RETRIEVAL_QUERY")[0]
    except Exception as e:
        if "429" in str(e) or "RESOURCE_EXHAUSTED" in str(e):
            fallback_count += 1
            print(f"[rag] 임베딩 한도 초과 → BM25 단독 검색: {query[:30]}", flush=True)
            return None
        raise
    _qcache[query] = v
    _QCACHE.write_text(json.dumps(_qcache), encoding="utf-8")
    return v
