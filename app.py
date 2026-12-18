"""데모 화면: streamlit run app.py"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).parent / "src"))

from ragent import agent, kg, llm  # noqa: E402
from ragent.config import DATA  # noqa: E402

st.set_page_config(page_title="Research Earnings Agent", layout="wide")
st.title("실적 코멘트 에이전트")
st.caption("DART 공시 기반 · 수치는 코드가 계산하고, AI는 쓰기만 합니다 · 모든 숫자와 원인 서술을 검증한 뒤 출력")

db = agent.facts_db()
c1, c2 = st.columns(2)
company = c1.selectbox("기업", list(db))
period = c2.selectbox("분기", sorted(db[company], reverse=True))

tab1, tab2, tab3, tab4 = st.tabs(["코멘트 생성", "팩트 테이블", "지식그래프", "평가 결과"])

def show(r: dict) -> None:
    v = r["verification"]
    st.markdown(r["comment"])
    m1, m2, m3 = st.columns(3)
    m1.metric("검증 결과", "통과" if v["passed"] else "실패")
    m2.metric("검증한 숫자", f"{v['n_ok']}/{v['n_numbers']}")
    m3.metric("작성 시도", r["attempts"])
    with st.expander("작성·검증 이력"):
        for h in r["history"]:
            st.markdown(f"**시도 {h['attempt']}** — {'통과' if h['report']['passed'] else '실패'}")
            st.text(h["draft"])
            for i in h["report"]["issues"]:
                st.write("·", i)
    with st.expander("근거 문서"):
        for i, s in enumerate(r["sources"], 1):
            st.markdown(f"**[S{i}]** {s['report']} · {s['section']} (접수번호 {s['rcept_no']})")
            st.caption(s["text"])


@st.cache_data
def saved_cases() -> dict:
    p = DATA / "eval" / "cases.json"
    if not p.exists():
        return {}
    return {(c["company"], c["period"]): c for c in json.loads(p.read_text(encoding="utf-8"))}


with tab1:
    saved = saved_cases().get((company, period))
    live = st.button("새로 생성 (LLM 호출 · 같은 입력이면 캐시 사용)", type="primary")
    if live:
        with st.spinner("검색 → 작성 → 검증 중"):
            r = agent.run(company, period)
        st.caption(f"LLM 호출 {llm.stats['calls']}회 · 캐시 재사용 {llm.stats['cache_hits']}회")
        show(r)
    elif saved:
        st.caption("저장된 평가 결과를 표시합니다 (API 호출 없음)")
        show(saved["agent"])
        with st.expander("비교: 검증 없는 LLM(베이스라인) 출력"):
            rb = saved["baseline_report"]
            st.text(saved["baseline"])
            st.write(f"숫자 {rb['n_numbers']}개 중 오류 {rb['n_bad']}개")
            for i in rb["issues"]:
                st.write("·", i)
    else:
        st.info("저장된 결과가 없습니다. 버튼을 눌러 생성하세요.")

with tab2:
    st.code(agent.fmt_fact(db[company][period]), language="markdown")
    chk = DATA / "checks.json"
    if chk.exists():
        cs = json.loads(chk.read_text(encoding="utf-8")).get(company, [])
        st.write(f"원천 데이터 정합성 점검 {len(cs)}건 · 불일치 {sum(not c['ok'] for c in cs)}건 (분기 합계 = 누적)")

with tab3:
    st.json(kg.context(kg.load(), company))

with tab4:
    p = DATA / "eval" / "summary.json"
    if p.exists():
        s = json.loads(p.read_text(encoding="utf-8"))
        st.json(s["summary"])
        st.dataframe(s["rows"])
    else:
        st.info("scripts/eval.py 를 먼저 실행하세요.")
