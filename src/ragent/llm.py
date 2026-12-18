"""LLM 호출 래퍼: 텍스트/JSON 생성(Gemini), 임베딩(로컬 또는 Gemini), 재시도, 응답 캐시."""
from __future__ import annotations

import hashlib
import json
import re
import time

from google import genai
from google.genai import types

from .config import EMBED_DIM, EMBED_MODEL, EMBED_PROVIDER, LLM_CACHE, LLM_CACHE_DIR, LLM_MODEL

_client: genai.Client | None = None


def client() -> genai.Client:
    global _client
    if _client is None:
        _client = genai.Client()
    return _client


def _retry(fn, tries: int = 10):
    delay = 4.0
    for i in range(tries):
        try:
            return fn()
        except Exception as e:  # 429/503 등 일시 오류
            msg = str(e)
            if i == tries - 1 or not any(k in msg for k in ("429", "503", "500", "UNAVAILABLE", "RESOURCE_EXHAUSTED", "deadline")):
                raise
            if "PerDay" in msg:
                raise  # 일일 한도는 기다려도 풀리지 않는다
            m = re.search(r"retry in ([\d.]+)s", msg)
            time.sleep(float(m.group(1)) + 2 if m else delay)
            delay = min(delay * 2, 60)


# 무료 등급 임베딩: 분당 3만 토큰. 보수적으로 분당 2만 토큰(한글 1자 ≈ 1토큰 가정)으로 맞춘다.
_EMBED_BUDGET = 20000
_embed_log: list[tuple[float, int]] = []


def _throttle(cost: int) -> None:
    while True:
        now = time.time()
        _embed_log[:] = [(t, c) for t, c in _embed_log if now - t < 60]
        if sum(c for _, c in _embed_log) + cost <= _EMBED_BUDGET or not _embed_log:
            _embed_log.append((now, cost))
            return
        time.sleep(60 - (now - _embed_log[0][0]) + 0.5)


def _cache_get(key: dict):
    if not LLM_CACHE:
        return None, None
    h = hashlib.md5(json.dumps(key, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    f = LLM_CACHE_DIR / f"{h}.json"
    return (json.loads(f.read_text(encoding="utf-8"))["out"] if f.exists() else None), f


def _cache_put(f, out) -> None:
    if f is not None:
        LLM_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"out": out}, ensure_ascii=False), encoding="utf-8")


stats = {"calls": 0, "cache_hits": 0}


def generate(prompt: str, system: str | None = None, temperature: float = 0.3, model: str | None = None) -> str:
    m = model or LLM_MODEL
    hit, f = _cache_get({"m": m, "s": system, "p": prompt, "t": temperature})
    if hit is not None:
        stats["cache_hits"] += 1
        return hit
    cfg = types.GenerateContentConfig(temperature=temperature, system_instruction=system)
    r = _retry(lambda: client().models.generate_content(model=m, contents=prompt, config=cfg))
    stats["calls"] += 1
    out = (r.text or "").strip()
    _cache_put(f, out)
    return out


def generate_json(prompt: str, system: str | None = None, schema: dict | None = None, temperature: float = 0.1) -> dict | list:
    cfg = types.GenerateContentConfig(
        temperature=temperature,
        system_instruction=system,
        response_mime_type="application/json",
        response_schema=schema,
    )
    hit, f = _cache_get({"m": LLM_MODEL, "s": system, "p": prompt, "t": temperature, "schema": schema})
    if hit is not None:
        stats["cache_hits"] += 1
        return hit
    r = _retry(lambda: client().models.generate_content(model=LLM_MODEL, contents=prompt, config=cfg))
    stats["calls"] += 1
    out = json.loads(r.text)
    _cache_put(f, out)
    return out


_local = None


def _embed_local(texts: list[str], task: str) -> list[list[float]]:
    """로컬 임베딩(기본 BGE-M3, 다국어): API 호출 없음. e5 계열이면 query:/passage: 접두어를 붙인다."""
    global _local
    if _local is None:
        from sentence_transformers import SentenceTransformer
        _local = SentenceTransformer(EMBED_MODEL, device="cpu")
        _local.max_seq_length = 512
    pre = ("query: " if task == "RETRIEVAL_QUERY" else "passage: ") if "e5" in EMBED_MODEL else ""
    v = _local.encode([pre + t for t in texts], batch_size=8, normalize_embeddings=True, show_progress_bar=False)
    return v.tolist()


def embed(texts: list[str], task: str = "RETRIEVAL_DOCUMENT") -> list[list[float]]:
    if EMBED_PROVIDER == "local":
        return _embed_local(texts, task)
    out: list[list[float]] = []
    for i in range(0, len(texts), 8):
        batch = texts[i:i + 8]
        _throttle(sum(len(t) for t in batch))
        cfg = types.EmbedContentConfig(task_type=task, output_dimensionality=EMBED_DIM)
        r = _retry(lambda: client().models.embed_content(model=EMBED_MODEL, contents=batch, config=cfg))
        out.extend(e.values for e in r.embeddings)
    return out
