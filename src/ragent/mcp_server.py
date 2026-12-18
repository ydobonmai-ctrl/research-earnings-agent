"""리서치 도구를 MCP 서버로 노출 (Claude Desktop/Code, Copilot Studio 등에서 호출).

실행: python -m ragent.mcp_server   (stdio)
"""
from __future__ import annotations

from mcp.server.mcpserver import MCPServer

from . import agent
from . import kg as kgm
from .verify import verify

server = MCPServer("research-agent", instructions=(
    "증권 리서치 보조 도구. 수치는 get_financials 결과만 사용하고, 원인 서술은 search_filings 근거를 인용하라. "
    "작성한 코멘트는 verify_comment 로 검증한 뒤 제시하라."))


def _periods(company: str) -> list[str]:
    return sorted(agent.facts_db().get(company, {}))


@server.tool(description="분석 가능한 기업과 분기 목록")
def list_companies() -> dict:
    return {c: _periods(c) for c in agent.facts_db()}


@server.tool(description="기업의 분기 실적 팩트 테이블(억원, 증감률, 영업이익률). 수치는 코드로 계산된 값이다.")
def get_financials(company: str, period: str) -> dict:
    db = agent.facts_db()
    if company not in db or period not in db[company]:
        return {"error": f"데이터 없음. 가능한 분기: {_periods(company)}"}
    return db[company][period]


@server.tool(description="DART 정기보고서 '사업의 내용' 하이브리드 검색(벡터+키워드). company 를 주면 해당 기업만.")
def search_filings(query: str, company: str | None = None, k: int = 5) -> list[dict]:
    return [{k2: c[k2] for k2 in ("id", "company", "report", "section", "score")} | {"text": c["text"][:700]}
            for c in agent.retriever().search(query, company=company, k=min(k, 10))]


@server.tool(description="지식그래프 조회: 업종·동종사·사업부문·제품·원재료(공유 기업)·관계 기업")
def kg_context(company: str) -> dict:
    return kgm.context(kgm.load(), company)


@server.tool(description="실적 코멘트 초안을 검증기로 점검: 팩트에 없는 숫자, 틀린 증감 방향, 근거 없는 원인 서술")
def verify_comment(company: str, period: str, text: str, n_sources: int = 0) -> dict:
    db = agent.facts_db()
    return verify(text, db[company][period], n_sources=n_sources)


@server.tool(description="검색·그래프·팩트를 조합해 실적 코멘트를 작성하고 검증·재작성까지 수행(LangGraph 에이전트)")
def draft_earnings_comment(company: str, period: str) -> dict:
    r = agent.run(company, period)
    return {k: r[k] for k in ("comment", "verification", "attempts", "sources")}


if __name__ == "__main__":
    server.run()
