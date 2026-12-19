"""검색 품질 측정: 벡터 단독 · BM25 단독 · 하이브리드(RRF) 비교.

정답이 정해진 질의를 만들기 위해, 공시 문단을 하나 고르고 LLM이 그 문단을 찾으려는 사람이 입력할 법한
질의를 '문단 표현을 그대로 베끼지 않고' 쓰게 한다. 정답 = 그 문단(같은 본문이 다른 보고서에 반복되면 모두 정답).
검색은 Agent와 같이 기업으로 한정하고, 본문이 같은 청크는 하나로 친다.

    python scripts/eval_retrieval.py            # 기업당 10문단, 결과는 data/eval/retrieval.json

질의는 두 종류: plain(자연스럽게 바꿔 쓰기)과 paraphrase(문단의 핵심 명사를 피하고 질문형·동의어로 쓰기).
plain은 문단 단어를 많이 공유해 키워드 검색에 유리하고, paraphrase는 뜻으로 찾는 능력을 본다.
"""
from __future__ import annotations

import json
import random
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ragent import llm, rag  # noqa: E402
from ragent.config import DATA  # noqa: E402

PER_COMPANY = 10
KS = (1, 3, 6)
DEPTH = 20

PROMPT = """다음은 한 기업 사업보고서의 문단입니다. 증권사 애널리스트가 실적 코멘트를 쓰다가 이 문단의 내용을
찾으려고 검색창에 입력할 질의를 하나 쓰세요.
- 15~40자, 한국어. 문단에 있는 표현을 그대로 이어 붙이지 말고 다른 말로 바꿔 쓰기
- 숫자·연도는 넣지 않기, 회사 이름도 넣지 않기(검색은 이미 이 회사로 한정됨)
- 문단이 목차·표 머리말·숫자 나열뿐이라 찾을 만한 내용이 없으면 usable=false

[섹션] {section}
[문단]
{text}"""

PROMPT_HARD = """다음은 한 기업 사업보고서의 문단입니다. 이 내용을 궁금해하는 투자자가 할 법한 질문을 하나 쓰세요.
- 15~40자, 한국어 질문형("~는?", "~어떻게 돼?" 등)
- 문단에 나오는 핵심 명사·용어는 쓰지 말고 동의어나 풀어 쓴 말로 표현(예: 원재료 → 들어가는 재료, 생산능력 → 최대로 만들 수 있는 양)
- 숫자·연도·회사 이름은 넣지 않기
- 문단이 목차·표 머리말·숫자 나열뿐이라 찾을 만한 내용이 없으면 usable=false

[섹션] {section}
[문단]
{text}"""

SCHEMA = {"type": "object", "properties": {"usable": {"type": "boolean"}, "query": {"type": "string"}},
          "required": ["usable", "query"]}


def key(text: str) -> str:
    return re.sub(r"\s+", "", text)[:200]


def hangul_ratio(s: str) -> float:
    s = re.sub(r"\s+", "", s)
    return len(re.findall(r"[가-힣]", s)) / max(1, len(s))


def dedup(idx_list, chunks, limit=DEPTH):
    out, seen = [], set()
    for i in idx_list:
        k = key(chunks[i]["text"])
        if k in seen:
            continue
        seen.add(k)
        out.append(k)
        if len(out) == limit:
            break
    return out


def main():
    r = rag.Retriever()
    chunks = r.chunks
    rng = random.Random(42)
    by_comp: dict[str, list[int]] = {}
    for i, c in enumerate(chunks):
        if len(c["text"]) >= 300 and hangul_ratio(c["text"]) >= 0.35:
            by_comp.setdefault(c["company"], []).append(i)

    items = []
    for comp in sorted(by_comp):
        pool = by_comp[comp][:]
        rng.shuffle(pool)
        seen_keys, n = set(), 0
        for i in pool:
            c = chunks[i]
            if key(c["text"]) in seen_keys:
                continue
            q = llm.generate_json(PROMPT.format(section=c["section"], text=c["text"][:1500]), schema=SCHEMA, temperature=0.2)
            if not q.get("usable") or not q.get("query", "").strip():
                continue
            h = llm.generate_json(PROMPT_HARD.format(section=c["section"], text=c["text"][:1500]), schema=SCHEMA, temperature=0.2)
            seen_keys.add(key(c["text"]))
            base = {"company": comp, "chunk": c["id"], "section": c["section"], "gold": key(c["text"])}
            items.append({**base, "kind": "plain", "query": q["query"].strip()})
            if h.get("usable") and h.get("query", "").strip():
                items.append({**base, "kind": "paraphrase", "query": h["query"].strip()})
            n += 1
            if n == PER_COMPANY:
                break

    methods = ("vector", "bm25", "hybrid")
    for it in items:
        comp, q = it["company"], it["query"]
        idx = [i for i, c in enumerate(chunks) if c["company"] == comp]
        bm = [i for i, _ in sorted(r.bm25.scores(rag._tokens(q), idx).items(), key=lambda x: -x[1])[:DEPTH * 3]]
        qv = rag._query_vec(q)
        res = r.col.query(query_embeddings=[qv], n_results=min(DEPTH * 3, len(idx)), where={"company": comp})
        vec = [r.by_id[x] for x in res["ids"][0] if x in r.by_id]
        hyb = [key(c["text"]) for c in r.search(q, company=comp, k=DEPTH)]
        ranks = {"vector": dedup(vec, chunks), "bm25": dedup(bm, chunks), "hybrid": hyb}
        it["rank"] = {m: (ranks[m].index(it["gold"]) + 1 if it["gold"] in ranks[m] else None) for m in methods}

    summary = {}
    for kind in ("plain", "paraphrase"):
        sub = [it for it in items if it["kind"] == kind]
        n = len(sub)
        overlap = sorted(len(set(rag._tokens(it["query"])) & set(rag._tokens(chunks[r.by_id[it["chunk"]]]["text"])))
                         / max(1, len(set(rag._tokens(it["query"])))) for it in sub)
        summary[kind] = {"n": n, "query_word_overlap_median": round(overlap[n // 2], 2)}
        for m in methods:
            rk = [it["rank"][m] for it in sub]
            summary[kind][m] = {**{f"recall@{k}": round(sum(1 for x in rk if x and x <= k) / n, 3) for k in KS},
                                f"mrr@{DEPTH}": round(sum(1 / x for x in rk if x) / n, 3)}
    out = {"per_company": PER_COMPANY, "depth": DEPTH, "summary": summary, "items": items}
    (DATA / "eval" / "retrieval.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    for kind, sm in summary.items():
        print(f"\n[{kind}] 질의 {sm['n']}개 · 질의 단어 중 원문에 있는 비율(중앙값) {sm['query_word_overlap_median']}")
        print(f"{'방식':8} " + " ".join(f"{'R@'+str(k):>6}" for k in KS) + f" {'MRR':>6}")
        for m in methods:
            s = sm[m]
            print(f"{m:8} " + " ".join(f"{s[f'recall@{k}']:6.3f}" for k in KS) + f" {s[f'mrr@{DEPTH}']:6.3f}")


if __name__ == "__main__":
    main()
