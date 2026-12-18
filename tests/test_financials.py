from ragent import dart, financials

# 단위: 원. 2025년 분기별 매출 100/110/120/130억, 영업이익 10/-5/12/20억 (가상의 값)
Q = {1: (100, 10), 2: (110, -5), 3: (120, 12), 4: (130, 20)}
E = 1e8


def fake(corp, y, q):
    if y != 2025:
        return []
    if q == 4:
        rev, op = sum(v[0] for v in Q.values()), sum(v[1] for v in Q.values())
        return [{"fs_div": "CFS", "account_nm": "매출액", "thstrm_amount": f"{rev * E:,.0f}", "rcept_no": "r4"},
                {"fs_div": "CFS", "account_nm": "영업이익", "thstrm_amount": f"{op * E:,.0f}", "rcept_no": "r4"}]
    crev = sum(Q[i][0] for i in range(1, q + 1))
    cop = sum(Q[i][1] for i in range(1, q + 1))
    return [{"fs_div": "CFS", "account_nm": "매출액", "thstrm_amount": f"{Q[q][0] * E:,.0f}", "thstrm_add_amount": f"{crev * E:,.0f}", "rcept_no": f"r{q}"},
            {"fs_div": "CFS", "account_nm": "영업이익", "thstrm_amount": f"{Q[q][1] * E:,.0f}", "thstrm_add_amount": f"{cop * E:,.0f}", "rcept_no": f"r{q}"}]


def test_q4_is_annual_minus_q3_cumulative(monkeypatch):
    monkeypatch.setattr(dart, "key_accounts", fake)
    cf = financials.load_company("테스트", "0", range(2025, 2026))
    assert cf.quarters["2025Q4"]["revenue"] == 130
    assert cf.quarters["2025Q4"]["op_income"] == 20
    assert all(c["ok"] for c in cf.checks)


def test_turnaround_and_no_pct_on_negative_base(monkeypatch):
    monkeypatch.setattr(dart, "key_accounts", fake)
    cf = financials.load_company("테스트", "0", range(2025, 2026))
    f = financials.derive(cf, 2025, 3)
    op = f["metrics"]["op_income"]
    assert op["qoq_turn"] == "흑자전환"
    assert op["qoq_pct"] is None          # 적자 기준 증감률은 계산하지 않는다
    assert f["op_margin_pct"] == 10.0
    assert f["op_margin_qoq_pp"] == round(10.0 - (-5 / 110 * 100), 1)
