"""리서치 온톨로지와 지식그래프.

온톨로지(클래스·관계)를 먼저 정하고, 공시 원문에서 LLM 이 그 틀에 맞는 것만 추출한다.
추출된 모든 관계는 근거 청크 id 를 갖고, 엔티티 이름이 근거 원문에 실제로 있어야 채택한다.
"""
from __future__ import annotations

import json
import re

import networkx as nx

from . import llm
from .config import KG_PATH

ONTOLOGY = {
    "classes": {
        "Company": "상장 기업",
        "Industry": "업종 (분석 대상 그룹)",
        "Segment": "사업부문 (공시상 보고 부문)",
        "Product": "주요 제품·서비스",
        "RawMaterial": "주요 원재료",
        "Market": "주요 판매 지역·고객군",
    },
    "relations": {
        "BELONGS_TO": ("Company", "Industry"),
        "HAS_SEGMENT": ("Company", "Segment"),
        "OFFERS": ("Segment", "Product"),
        "USES": ("Company", "RawMaterial"),
        "SELLS_TO": ("Company", "Market"),
        "COMPETES_WITH": ("Company", "Company"),
        "SUPPLIES_TO": ("Company", "Company"),  # 공급사 → 고객사 방향
        "PARTNERS_WITH": ("Company", "Company"),
        "PEER_OF": ("Company", "Company"),
    },
}

INDUSTRY = {
    "삼성전자": "반도체", "SK하이닉스": "반도체",
    "LG에너지솔루션": "2차전지", "삼성SDI": "2차전지", "에코프로비엠": "2차전지",
    "현대자동차": "자동차", "기아": "자동차",
    "NAVER": "인터넷 플랫폼", "카카오": "인터넷 플랫폼",
    "아모레퍼시픽": "화장품", "LG생활건강": "화장품",
}

SCHEMA = {
    "type": "object",
    "properties": {
        "segments": {"type": "array", "items": {"type": "object", "properties": {
            "name": {"type": "string"}, "products": {"type": "array", "items": {"type": "string"}},
            "evidence": {"type": "string"}}, "required": ["name", "products", "evidence"]}},
        "raw_materials": {"type": "array", "items": {"type": "object", "properties": {
            "name": {"type": "string"}, "evidence": {"type": "string"}}, "required": ["name", "evidence"]}},
        "markets": {"type": "array", "items": {"type": "object", "properties": {
            "name": {"type": "string"}, "evidence": {"type": "string"}}, "required": ["name", "evidence"]}},
        "related_companies": {"type": "array", "items": {"type": "object", "properties": {
            "name": {"type": "string"}, "relation": {"type": "string", "enum": ["COMPETITOR", "SUPPLIER", "CUSTOMER", "PARTNER"]},
            "evidence": {"type": "string"}}, "required": ["name", "relation", "evidence"]}},
    },
    "required": ["segments", "raw_materials", "markets", "related_companies"],
}

PROMPT = """너는 증권사 리서치센터의 데이터 엔지니어다. 아래 공시 원문 조각에서 온톨로지에 맞는 정보만 추출하라.
- 원문에 명시된 것만. 추측 금지. 이름은 원문 표기 그대로.
- evidence 에는 근거가 된 조각의 id (예: C3) 하나만 적는다.
- 제품·원재료는 회사당 각각 최대 8개, 대표적인 것만.
- related_companies: 원문에 경쟁사/공급사/고객사로 명시된 회사만. relation 은 대상 기업 입장에서 정한다.
  SUPPLIER = 대상 기업에 원재료·부품·서비스를 '파는' 회사 (매입처). 예: 원재료 매입처 표에 나온 회사
  CUSTOMER = 대상 기업의 제품을 '사는' 회사 (매출처). 예: 주요 매출처·고객 표에 나온 회사
  COMPETITOR = 경쟁사
  PARTNER = 제휴·협업 상대 (사고파는 관계가 원문에 없으면 공급사·고객사가 아니라 PARTNER)
  회계법인·법무법인, 대상 기업 자신은 넣지 않는다.

[대상 기업] {company}
[원문 조각]
{chunks}
"""


def _norm(s: str) -> str:
    return re.sub(r"[\s()·,]", "", s).lower()


def _in_text(name: str, text: str) -> bool:
    n = _norm(name)
    return len(n) >= 2 and n in _norm(text)


def extract(company: str, chunks: list[dict]) -> tuple[dict, dict]:
    """반환: (추출 결과, 검증 통계)."""
    pick = [c for c in chunks if any(k in c["section"] for k in ("개요", "주요 제품", "원재료", "매출", "판매"))][:10]
    if not pick:
        pick = chunks[:8]
    ids = {f"C{i}": c for i, c in enumerate(pick)}
    body = "\n\n".join(f"<{k} section='{c['section']}'>\n{c['text'][:1500]}\n</{k}>" for k, c in ids.items())
    data = llm.generate_json(PROMPT.format(company=company, chunks=body), schema=SCHEMA)
    stats = {"proposed": 0, "accepted": 0, "rejected": []}

    def ok(name: str, ev: str) -> str | None:
        stats["proposed"] += 1
        c = ids.get(ev.strip())
        if c and _in_text(name, c["text"]):
            stats["accepted"] += 1
            return c["id"]
        stats["rejected"].append(name)
        return None

    out = {"segments": [], "raw_materials": [], "markets": [], "related_companies": []}
    for s in data.get("segments", []):
        cid = ok(s["name"], s["evidence"])
        if cid:
            prods = [p for p in s.get("products", []) if _in_text(p, ids[s["evidence"].strip()]["text"])]
            out["segments"].append({"name": s["name"], "products": prods, "chunk": cid})
    for key in ("raw_materials", "markets"):
        for r in data.get(key, []):
            cid = ok(r["name"], r["evidence"])
            if cid:
                out[key].append({"name": r["name"], "chunk": cid})
    for r in data.get("related_companies", []):
        cid = ok(r["name"], r["evidence"])
        if cid:
            out["related_companies"].append({"name": r["name"], "relation": r["relation"], "chunk": cid})
    return out, stats


def build(extractions: dict[str, dict]) -> nx.MultiDiGraph:
    g = nx.MultiDiGraph()
    names = set(INDUSTRY)

    def node(kind: str, name: str) -> str:
        nid = f"{kind}:{name}"
        g.add_node(nid, kind=kind, name=name)
        return nid

    for comp, ind in INDUSTRY.items():
        g.add_edge(node("Company", comp), node("Industry", ind), rel="BELONGS_TO", source="rule")
    for comp, ex in extractions.items():
        c = node("Company", comp)
        for s in ex["segments"]:
            sid = node("Segment", f"{comp}/{s['name']}")
            g.add_edge(c, sid, rel="HAS_SEGMENT", chunk=s["chunk"])
            for p in s["products"]:
                g.add_edge(sid, node("Product", p), rel="OFFERS", chunk=s["chunk"])
        for r in ex["raw_materials"]:
            g.add_edge(c, node("RawMaterial", r["name"]), rel="USES", chunk=r["chunk"])
        for r in ex["markets"]:
            g.add_edge(c, node("Market", r["name"]), rel="SELLS_TO", chunk=r["chunk"])
        for r in ex["related_companies"]:
            other = next((n for n in names if _norm(n) == _norm(r["name"])), r["name"])
            if _norm(other) == _norm(comp) or _norm(comp) in _norm(other) or re.search(r"(회계법인|법무법인)", other):
                continue  # 자기 자신·감사인 제외
            if r["relation"] == "SUPPLIER":  # 상대가 대상 기업에 공급
                g.add_edge(node("Company", other), c, rel="SUPPLIES_TO", chunk=r["chunk"])
            elif r["relation"] == "CUSTOMER":  # 대상 기업이 상대에 공급
                g.add_edge(c, node("Company", other), rel="SUPPLIES_TO", chunk=r["chunk"])
            elif r["relation"] == "PARTNER":
                g.add_edge(c, node("Company", other), rel="PARTNERS_WITH", chunk=r["chunk"])
            else:
                g.add_edge(c, node("Company", other), rel="COMPETES_WITH", chunk=r["chunk"])
    comps = list(INDUSTRY)
    for a in comps:
        for b in comps:
            if a < b and INDUSTRY[a] == INDUSTRY[b]:
                g.add_edge(f"Company:{a}", f"Company:{b}", rel="PEER_OF", source="rule")
    return g


def save(g: nx.MultiDiGraph) -> None:
    KG_PATH.write_text(json.dumps(nx.node_link_data(g, edges="edges"), ensure_ascii=False, indent=1), encoding="utf-8")


def load(path=None) -> nx.MultiDiGraph:
    path = path or KG_PATH
    if not path.exists():
        return nx.MultiDiGraph()
    return nx.node_link_graph(json.loads(path.read_text(encoding="utf-8")), edges="edges", multigraph=True, directed=True)


def peers(g: nx.MultiDiGraph, company: str) -> list[str]:
    c = f"Company:{company}"
    out = set()
    for u, v, d in list(g.out_edges(c, data=True)) + list(g.in_edges(c, data=True)):
        if d.get("rel") == "PEER_OF":
            out.add(g.nodes[v if u == c else u]["name"])
    return sorted(out)


def context(g: nx.MultiDiGraph, company: str) -> dict:
    """에이전트가 쓰는 그래프 컨텍스트: 부문/제품, 원재료(공유 기업 포함), 시장, 관계 기업."""
    c = f"Company:{company}"
    if c not in g:
        return {}
    segs, mats, mkts, rels = [], [], [], []
    for _, v, d in g.out_edges(c, data=True):
        rel, name = d.get("rel"), g.nodes[v]["name"]
        if rel == "HAS_SEGMENT":
            prods = [g.nodes[p]["name"] for _, p, dd in g.out_edges(v, data=True) if dd.get("rel") == "OFFERS"]
            segs.append({"segment": name.split("/", 1)[-1], "products": prods})
        elif rel == "USES":
            shared = sorted({g.nodes[u]["name"] for u, _, dd in g.in_edges(v, data=True) if dd.get("rel") == "USES" and u != c})
            mats.append({"material": name, "also_used_by": shared})
        elif rel == "SELLS_TO":
            mkts.append(name)
        elif rel in ("COMPETES_WITH", "SUPPLIES_TO"):
            rels.append({"relation": rel, "company": name})
    for u, _, d in g.in_edges(c, data=True):
        if d.get("rel") == "SUPPLIES_TO":
            rels.append({"relation": "SUPPLIED_BY", "company": g.nodes[u]["name"]})
    return {"industry": next((g.nodes[v]["name"] for _, v, d in g.out_edges(c, data=True) if d.get("rel") == "BELONGS_TO"), None),
            "peers": peers(g, company), "segments": segs, "raw_materials": mats, "markets": mkts, "relations": rels}


def to_cypher(g: nx.MultiDiGraph) -> str:
    """Neo4j 로 옮길 수 있는 Cypher 스크립트."""
    lines = []
    for n, d in g.nodes(data=True):
        lines.append(f"MERGE (:{d['kind']} {{name: {json.dumps(d['name'], ensure_ascii=False)}}});")
    for u, v, d in g.edges(data=True):
        a, b = g.nodes[u], g.nodes[v]
        props = {k: d[k] for k in ("chunk", "source") if k in d}
        lines.append(
            f"MATCH (a:{a['kind']} {{name: {json.dumps(a['name'], ensure_ascii=False)}}}), "
            f"(b:{b['kind']} {{name: {json.dumps(b['name'], ensure_ascii=False)}}}) "
            f"MERGE (a)-[:{d['rel']} {json.dumps(props, ensure_ascii=False)}]->(b);".replace('"chunk"', "chunk").replace('"source"', "source"))
    return "\n".join(lines)
