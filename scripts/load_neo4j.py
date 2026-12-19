"""지식그래프 + 경영진 발언 + 분기 실적을 Neo4j에 적재.

접속 정보는 .env 의 NEO4J_URI / NEO4J_USERNAME / NEO4J_PASSWORD 에서 읽는다 (출력하지 않음).
    python scripts/load_neo4j.py          # 전체 다시 적재
    python scripts/load_neo4j.py --check  # 예시 질의만 실행

그래프 모델
  (:Company)-[:HAS_SEGMENT]->(:Segment)-[:OFFERS]->(:Product), (:Company)-[:USES]->(:RawMaterial) ...
  (:Company)-[:SUPPLIES_TO]->(:Company)            공급사 → 고객사
  (:Company)-[:REPORTED]->(:Quarter)               분기 실적 (억원)
  (:Company)-[:SAID]->(:Statement)                 경영진 발언 (원문 인용·목표 시점·판정)
  (:Statement)-[:FROM]->(:Source)                  보도자료·컨퍼런스콜 속기록
  (:Statement)-[:ABOUT]->(:Segment|:Product|:Market|:Topic)
  (:Statement)-[:VERIFIED_BY]->(:Quarter)          판정에 쓴 분기
  (:Statement)-[:MENTIONS]->(:Company)
"""
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, "src")
from neo4j import GraphDatabase  # noqa: E402

from ragent import config, kg  # noqa: E402,F401  (config 가 .env 를 읽는다)

QUERIES = {
    "HBM 관련 발언과 판정": """
        MATCH (c:Company)-[:SAID]->(s:Statement)
        WHERE s.quote CONTAINS 'HBM'
        RETURN c.name AS 기업, s.said_period AS 발언분기, s.target_period AS 목표시점, s.verdict AS 판정, left(s.quote, 60) AS 발언""",
    "목표 시점이 지났는데 틀린 발언 (숫자로 확인)": """
        MATCH (c:Company)-[:SAID]->(s:Statement {verdict:'틀림'})-[:VERIFIED_BY]->(q:Quarter)
        RETURN c.name AS 기업, left(s.quote, 50) AS 발언, q.period AS 확인분기, q.op_margin_pct AS 영업이익률, coalesce(s.review_reason, left(s.evidence, 70)) AS 근거""",
    "4분기에 확인할 발언 수 (검증 대기)": """
        MATCH (c:Company)-[:SAID]->(s:Statement {verdict:'검증 대기'})
        RETURN c.name AS 기업, count(s) AS 대기 ORDER BY 대기 DESC""",
    "삼성SDI로 이어지는 2단계 공급망 (공급사의 공급사)": """
        MATCH p=(:Company)-[:SUPPLIES_TO]->(:Company)-[:SUPPLIES_TO]->(:Company {name:'삼성SDI'})
        RETURN [n IN nodes(p) | n.name] AS 경로
        ORDER BY 경로""",
    "삼성SDI의 고객사가 한 발언 (공급망 + 발언 연결)": """
        MATCH (:Company {name:'삼성SDI'})-[:SUPPLIES_TO]->(c:Company)-[:SAID]->(s:Statement)
        WHERE s.verdict <> '중복'
        RETURN c.name AS 고객사, s.said_period AS 발언분기, s.target_period AS 목표시점,
               s.verdict AS 판정, left(s.quote, 50) AS 발언
        ORDER BY s.said_period, s.target_period LIMIT 5""",
}


def norm(s: str) -> str:
    return re.sub(r"[\s()·,/]", "", s).lower()


def driver():
    uri, user, pw = (os.environ.get(k) for k in ("NEO4J_URI", "NEO4J_USERNAME", "NEO4J_PASSWORD"))
    if not (uri and user and pw):
        sys.exit(".env 에 NEO4J_URI / NEO4J_USERNAME / NEO4J_PASSWORD 가 필요합니다")
    # 윈도우 Python 의 시스템 인증서로는 Aura 인증서 검증이 실패해 certifi 인증서 묶음을 쓴다 (검증은 그대로 함)
    import certifi
    import neo4j
    return GraphDatabase.driver(uri.replace("neo4j+s://", "neo4j://"), auth=(user, pw), encrypted=True,
                                trusted_certificates=neo4j.TrustCustomCAs(certifi.where()))


def load(tx_run):
    g = kg.load()
    tx_run("MATCH (n) DETACH DELETE n")
    for label in ("Company", "Segment", "Product", "RawMaterial", "Market", "Industry", "Topic", "Statement", "Source", "Quarter"):
        tx_run(f"CREATE CONSTRAINT IF NOT EXISTS FOR (n:{label}) REQUIRE n.id IS UNIQUE")

    # 1) 지식그래프
    by_kind: dict[str, list] = {}
    for nid, d in g.nodes(data=True):
        by_kind.setdefault(d["kind"], []).append({"id": nid, "name": d["name"]})
    for kind, rows in by_kind.items():
        tx_run(f"UNWIND $rows AS r MERGE (n:{kind} {{id:r.id}}) SET n.name = r.name", rows=rows)
    by_rel: dict[str, list] = {}
    for u, v, d in g.edges(data=True):
        by_rel.setdefault(d["rel"], []).append({"u": u, "v": v, "chunk": d.get("chunk"), "source": d.get("source")})
    for rel, rows in by_rel.items():
        tx_run(f"UNWIND $rows AS r MATCH (a {{id:r.u}}), (b {{id:r.v}}) "
               f"CREATE (a)-[:{rel} {{chunk:r.chunk, source:r.source}}]->(b)", rows=rows)

    # 2) 분기 실적
    cases = json.load(open("lambda/build/cases.json", encoding="utf-8"))
    qrows = []
    for key, c in cases.items():
        f = c["fact"]
        m = f["metrics"]
        qrows.append({"id": f"Quarter:{key}", "company": f"Company:{f['company']}", "period": f["period"],
                      "revenue_eok": m["revenue"]["value_eok"], "op_income_eok": m["op_income"]["value_eok"],
                      "revenue_qoq_pct": m["revenue"]["qoq_pct"], "op_income_qoq_pct": m["op_income"]["qoq_pct"],
                      "op_margin_pct": f.get("op_margin_pct"), "rcept_no": f.get("rcept_no")})
    tx_run("""UNWIND $rows AS r MATCH (c:Company {id:r.company})
              MERGE (q:Quarter {id:r.id})
              SET q.period = r.period, q.revenue_eok = r.revenue_eok, q.op_income_eok = r.op_income_eok,
                  q.revenue_qoq_pct = r.revenue_qoq_pct, q.op_income_qoq_pct = r.op_income_qoq_pct,
                  q.op_margin_pct = r.op_margin_pct, q.rcept_no = r.rcept_no
              MERGE (c)-[:REPORTED]->(q)""", rows=qrows)

    # 3) 경영진 발언
    names = {norm(d["name"]): nid for nid, d in g.nodes(data=True)}
    srows = []
    for s in json.load(open("data/guidance.json", encoding="utf-8"))["statements"]:
        comp = f"Company:{s['company']}"
        subj = None
        if s["subject_kind"] != "Company":
            key = norm(s["subject"])
            subj = next((nid for n, nid in names.items() if len(key) >= 2 and (key == n or key in n.split("/")[-1])), None)
            subj = subj or f"Topic:{s['company']}/{s['subject']}"
        c = s["check"]
        srows.append({
            "id": f"Statement:{s['id']}", "company": comp, "subject": subj, "subject_name": s["subject"],
            "quote": s["quote"], "speaker": s["speaker"], "said_period": s["said_period"], "target_period": s["target_period"],
            "metric": s["metric"], "direction": s["direction"], "magnitude": s["magnitude"], "measurable": s.get("measurable", True),
            "verdict": s["final"], "llm_verdict": c["verdict"], "check_by": c.get("by"), "evidence": c.get("evidence", ""),
            "review_reason": (s.get("review") or {}).get("reason"),
            "quarter": f"Quarter:{s['company']}|{c['check_period']}" if c.get("check_period") else None,
            "source": f"Source:{s['company']}|{s['said_period']}", "source_type": s["source_type"], "url": s["url"],
            "mentions": [f"Company:{x}" for x in s["companies"]],
        })
    tx_run("""UNWIND $rows AS r
              MATCH (c:Company {id:r.company})
              CREATE (s:Statement {id:r.id, quote:r.quote, speaker:r.speaker, said_period:r.said_period,
                      target_period:r.target_period, metric:r.metric, direction:r.direction, magnitude:r.magnitude,
                      measurable:r.measurable, verdict:r.verdict, llm_verdict:r.llm_verdict, check_by:r.check_by,
                      evidence:r.evidence, review_reason:r.review_reason})
              MERGE (c)-[:SAID]->(s)
              MERGE (src:Source {id:r.source}) SET src.type = r.source_type, src.url = r.url
              MERGE (s)-[:FROM]->(src)
              WITH r, s
              CALL (r, s) { WITH r, s WHERE r.subject IS NOT NULL
                  MERGE (t {id:r.subject}) ON CREATE SET t:Topic, t.name = r.subject_name
                  MERGE (s)-[:ABOUT]->(t) }
              CALL (r, s) { WITH r, s WHERE r.quarter IS NOT NULL
                  MATCH (q:Quarter {id:r.quarter}) MERGE (s)-[:VERIFIED_BY]->(q) }
              CALL (r, s) { UNWIND r.mentions AS m
                  MATCH (o:Company {id:m}) MERGE (s)-[:MENTIONS]->(o) }""", rows=srows)


def main():
    with driver() as d:
        d.verify_connectivity()
        with d.session() as ses:
            if "--check" not in sys.argv:
                load(lambda q, **kw: ses.run(q, **kw).consume())
            counts = ses.run("MATCH (n) RETURN labels(n)[0] AS l, count(*) AS c ORDER BY c DESC").data()
            rels = ses.run("MATCH ()-[r]->() RETURN count(r) AS c").single()["c"]
            print("노드", sum(x["c"] for x in counts), {x["l"]: x["c"] for x in counts}, "| 관계", rels)
            saved = {"counts": {x["l"]: x["c"] for x in counts}, "relationships": rels, "queries": []}
            for title, q in QUERIES.items():
                rows = ses.run(q).data()
                saved["queries"].append({"title": title, "cypher": "\n".join(("  " if l.startswith(" " * 15) else "") + l.strip() for l in q.strip("\n").splitlines()), "rows": rows})
                print(f"\n[{title}]")
                for row in rows:
                    print("  ", row)
            Path("data/neo4j_queries.json").write_text(json.dumps(saved, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
