"""실적 코멘트 검증 API (AWS Lambda, 함수 URL).

POST {"company": "삼성전자", "period": "2026Q3", "text": "..."}
→ 검증기(verify.py)가 팩트 테이블·공시 근거와 대조한 결과를 돌려준다. LLM 호출 없음.
"""
import json
import os

from ragent.verify import verify

with open(os.path.join(os.path.dirname(__file__), "cases.json"), encoding="utf-8") as f:
    CASES = json.load(f)

MAX_TEXT = 3000


def _resp(code, body):
    return {"statusCode": code, "headers": {"Content-Type": "application/json; charset=utf-8"},
            "body": json.dumps(body, ensure_ascii=False)}


def lambda_handler(event, context):
    method = (event.get("requestContext", {}).get("http", {}) or {}).get("method", "POST")
    if method == "GET":
        return _resp(200, {"cases": sorted(CASES)})
    try:
        body = event.get("body") or "{}"
        if event.get("isBase64Encoded"):
            import base64
            body = base64.b64decode(body).decode("utf-8")
        req = json.loads(body)
        key = f"{req['company']}|{req['period']}"
        text = str(req["text"])[:MAX_TEXT]
    except (KeyError, ValueError, TypeError):
        return _resp(400, {"error": "company, period, text 가 필요합니다"})
    case = CASES.get(key)
    if not case:
        return _resp(404, {"error": f"데이터 없음: {key}"})
    rep = verify(text, case["fact"], case["peer_facts"], sources=case["sources"])
    rep["claims"] = [{"text": c["text"], "status": c["status"], "matched": c.get("matched")} for c in rep["claims"]]
    return _resp(200, rep)
