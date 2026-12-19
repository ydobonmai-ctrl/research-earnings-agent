from ragent.verify import extract_claims, verify

FACT = {
    "company": "테스트",
    "period": "2026Q3",
    "metrics": {
        "revenue": {"label": "매출액", "value_eok": 312345, "prev_q_eok": 300000, "prev_y_eok": 280000,
                    "qoq_pct": 4.1, "yoy_pct": 11.6, "qoq_turn": None, "yoy_turn": None},
        "op_income": {"label": "영업이익", "value_eok": 21500, "prev_q_eok": 25000, "prev_y_eok": -3000,
                      "qoq_pct": -14.0, "yoy_pct": None, "qoq_turn": None, "yoy_turn": "흑자전환"},
    },
    "op_margin_pct": 6.9,
    "op_margin_prev_q_pct": 8.3,
    "op_margin_prev_y_pct": -1.1,
    "op_margin_yoy_pp": 8.0,
    "op_margin_qoq_pp": -1.4,
}


def test_amount_units():
    cs = {c.text: c.value for c in extract_claims("매출액 31조 2,345억원, 영업이익 2.2조원, 순이익 1,234억 원")}
    assert cs["31조 2,345억원"] == 312345
    assert cs["2.2조원"] == 22000
    assert cs["1,234억 원"] == 1234


def test_pass_with_correct_numbers():
    text = ("3분기 매출액은 31조 2,345억원으로 전년 대비 11.6% 증가했다. "
            "영업이익은 2조 1,500억원으로 전분기 대비 14.0% 감소했으나 전년 대비 흑자전환했다. "
            "영업이익률은 6.9%로 전분기 대비 1.4%p 하락했다.")
    r = verify(text, FACT)
    assert r["passed"], r["issues"]
    assert r["n_numbers"] == 6


def test_rounded_jo_is_ok():
    r = verify("매출액은 31.2조원을 기록했다.", FACT)
    assert r["passed"], r["issues"]


def test_wrong_number_and_sign():
    r = verify("매출액은 전년 대비 12.6% 증가했고 영업이익은 전분기 대비 14.0% 증가했다.", FACT)
    assert not r["passed"]
    kinds = {c["text"]: c["status"] for c in r["claims"]}
    assert kinds["12.6%"] == "unsupported"
    assert kinds["14.0%"] == "wrong_sign"


def test_fake_turnaround_and_uncited_cause():
    r = verify("매출액은 적자전환했다. 영업이익 감소는 HBM 출하 부진 영향이다.", FACT, n_sources=2)
    assert any("적자전환" in i for i in r["issues"])
    assert any("근거 인용 없는" in i for i in r["issues"])


def test_citation_range():
    r = verify("영업이익 감소는 재고평가손실 영향이다 [S3].", FACT, n_sources=2)
    assert any("[S3]" in i for i in r["issues"])


def test_superlative_needs_citation():
    r = verify("테스트, 3분기 사상 최대 실적\n- 매출액은 31.2조원을 기록했다.", FACT)
    assert any("최상급" in i for i in r["issues"])
    r = verify("- 3분기 매출은 분기 기준 역대 최대를 기록했다 [S1].", FACT, n_sources=3)
    assert r["passed"], r["issues"]


def test_number_from_cited_source():
    src = ["당사는 2026년 신·증설 투자에 37,564억원을 집행하였습니다."]
    ok = verify("- 신·증설 투자에 3.8조원을 집행했다 [S1].", FACT, sources=src)
    assert ok["passed"], ok["issues"]
    bad = verify("- 신·증설 투자에 4.5조원을 집행했다 [S1].", FACT, sources=src)
    assert not bad["passed"]
    nocite = verify("- 신·증설 투자에 3.8조원을 집행했다.", FACT, sources=src)
    assert not nocite["passed"]  # 인용이 없으면 원문 숫자로 인정하지 않음


def test_lower_bound_phrase():
    assert verify("매출 31조 원 돌파", FACT)["passed"]
    assert not verify("매출 35조 원 돌파", FACT)["passed"]


def test_pct_with_thousands_separator():
    c = extract_claims("영업이익은 1,191.5% 증가")[0]
    assert c.value == 1191.5


def test_sign_and_direction_word_duplicated():
    from ragent.verify import verify
    fact = {"metrics": {}, "op_margin_pct": None}
    r = verify("영업이익은 전년동기 대비 -20.8% 감소했다.", fact)
    assert any("중복" in i for i in r["issues"])
    r2 = verify("순이익은 -2,969억원을 기록했다.", fact)
    assert not any("중복" in i for i in r2["issues"])


def test_period_mismatch():
    # 숫자는 2026년 3분기 값과 같지만 다른 분기라고 쓰면 실패
    r = verify("2026년 4분기 매출액은 31조 2,345억원이다.", FACT)
    assert not r["passed"] and r["n_ok"] == 0
    assert any("숫자표에 없는 기간" in i for i in r["issues"])
    assert not verify("2025년 4분기 매출액은 31조 2,345억원이다.", FACT)["passed"]
    assert not verify("1분기 매출액은 31조 2,345억원이다.", FACT)["passed"]


def test_period_allowed():
    # 당분기·전분기·전년동기, 연도 생략, 숫자 없는 전망 문장은 통과
    assert verify("2026년 3분기 매출액은 31조 2,345억원으로 2분기 대비 4.1% 증가했다.", FACT)["passed"]
    assert verify("26년 3분기 매출액은 31조 2,345억원으로 2025년 3분기 대비 11.6% 증가했다.", FACT)["passed"]
    assert verify("4분기에는 수요 회복이 기대된다. 분기보고서 기준 매출액은 31조 2,345억원이다.", FACT)["passed"]


def test_subject_period_value():
    # 전분기를 주어로 쓰면 숫자도 전분기 값이어야 한다 (31조 2,345억원은 당분기 값)
    r = verify("2026년 2분기 매출액은 31조 2,345억원이다.", FACT)
    assert not r["passed"] and any("기간과 맞지 않는 숫자" in i for i in r["issues"])
    assert verify("2분기 매출액은 30조원이었다.", FACT)["passed"]
    # '2분기 대비'는 비교 대상이므로 주어 기간이 아님
    assert verify("3분기 매출액은 31조 2,345억원으로 2분기 대비 4.1% 증가했다.", FACT)["passed"]


def test_period_nearest_mention():
    # 한 문장에 당분기와 전분기가 함께 있어도, 숫자는 바로 앞에 쓴 기간의 값이어야 한다
    r = verify("2026년 3분기 매출액은 31조 2,345억원으로, 2분기 매출액은 31조 2,345억원이었다.", FACT)
    assert not r["passed"] and r["n_ok"] == 1
    assert verify("2분기 매출액 30조원에서 3분기 31조 2,345억원으로 4.1% 증가했다.", FACT)["passed"]
    assert verify("3분기 영업이익률은 6.9%로 전분기 8.3%에서 1.4%p 하락했다.", FACT)["passed"]
