"""프로젝트 공통 설정."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")

DATA = ROOT / "data"
RAW = DATA / "raw"          # DART 원본 응답 캐시
CHROMA_DIR = DATA / "chroma"
KG_PATH = DATA / "kg.json"
FACTS_PATH = DATA / "facts.json"
CHUNKS_PATH = DATA / "chunks.jsonl"

for p in (DATA, RAW):
    p.mkdir(parents=True, exist_ok=True)

DART_API_KEY = os.getenv("DART_API_KEY", "")
LLM_MODEL = os.getenv("LLM_MODEL", "gemini-2.5-flash")
# 임베딩: 기본은 로컬 모델(API 호출·과금 없음). EMBED_PROVIDER=gemini 로 바꾸면 Gemini 임베딩 사용
EMBED_PROVIDER = os.getenv("EMBED_PROVIDER", "local")
EMBED_MODEL = os.getenv("EMBED_MODEL", "BAAI/bge-m3" if EMBED_PROVIDER == "local" else "gemini-embedding-001")
EMBED_DIM = 768  # Gemini 임베딩 출력 차원 (로컬 모델은 자체 차원 사용)
# LLM 응답 디스크 캐시: 같은 입력이면 다시 호출하지 않는다 (LLM_CACHE=0 으로 끄기)
LLM_CACHE = os.getenv("LLM_CACHE", "1") != "0"
LLM_CACHE_DIR = DATA / "llm_cache"

# 분석 대상: 업종이 겹치도록 골라 동종사 비교(지식그래프)가 의미 있게 한다.
UNIVERSE = [
    "삼성전자", "SK하이닉스",
    "LG에너지솔루션", "삼성SDI", "에코프로비엠",
    "현대자동차", "기아",
    "NAVER", "카카오",
    "아모레퍼시픽", "LG생활건강",
]
