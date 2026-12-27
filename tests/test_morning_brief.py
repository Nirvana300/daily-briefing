# -*- coding: utf-8 -*-
"""디스코드 한 장 브리핑 테스트 (네트워크 사용 안 함)."""
from datetime import date
from types import SimpleNamespace

import pandas as pd
import pytest

from src.formatters import chunk_content_by_max_words
from src.services import morning_brief as brief

LAST_DAY = date(2026, 12, 11)


def _frame(closes, last_day=LAST_DAY, high_gap=1.0):
    index = pd.bdate_range(end=last_day, periods=len(closes), tz="Asia/Seoul")
    closes = pd.Series([float(value) for value in closes], index=index)
    return pd.DataFrame({"Close": closes, "High": closes + high_gap})


def _result(code="005930.KS", sentence="반등 때 비중을 줄이세요."):
    return SimpleNamespace(
        code=code,
        name="삼성전자",
        operation_advice="비중축소",
        success=True,
        dashboard={"core_conclusion": {"one_sentence": sentence}},
    )


@pytest.fixture
def use_prices(monkeypatch):
    monkeypatch.setattr(brief, "get_effective_trading_date", lambda market: LAST_DAY)

    def _use(load):
        monkeypatch.setattr(brief, "_load_daily", load)

    return _use


def test_numbers_come_from_daily_bars(use_prices):
    # 100일은 200, 최근 20일은 100, 마지막 날 150: 35일 평균(약 144.3)보다 위, 120일 평균보다 아래
    use_prices(lambda symbol: _frame([200] * 110 + [100] * 20 + [150]))

    lines = brief.build_morning_brief([_result()]).splitlines()

    assert lines[0].startswith("**오늘 자세** 코스피 단기 ✓ 스윙 ✗ · 코스닥 단기 ✓ 스윙 ✗")
    assert lines[1].startswith("**지난밤 미국** (12/11 마감) S&P500 +50.00%")
    assert lines[3] == "**삼성전자** 비중축소 — 반등 때 비중을 줄이세요."
    assert lines[4] == "오늘 볼 가격: 20일 평균 102원 · 20일 최고 151원"
    assert lines[5] == "짝꿍 마이크론 +50.00% (같은 메모리 반도체 회사)"
    assert lines[-1] == brief.RULE_LINE


def test_failed_or_stale_prices_are_not_invented(use_prices):
    def load(symbol):
        if symbol == "^GSPC":
            raise RuntimeError("network")
        return _frame([100] * 130, last_day=date(2026, 12, 10))

    use_prices(load)
    text = brief.build_morning_brief([_result()])

    assert "코스피 단기 확인 못 함 스윙 확인 못 함" in text
    assert "S&P500 확인 못 함" in text
    assert "20일 평균 확인 못 함 · 20일 최고 확인 못 함" in text
    assert "짝꿍 마이크론 확인 못 함" in text
    assert "📰 확인 못 함" in text


def test_unfinished_session_is_ignored(use_prices):
    frame = _frame([100] * 129 + [110, 999], last_day=date(2026, 12, 14))
    use_prices(lambda symbol: frame)
    assert "S&P500 +10.00%" in brief.build_morning_brief([])


def test_unverifiable_numbers_in_ai_sentence_are_dropped():
    assert brief._conclusion(_result(sentence="268,000원을 지키면 사세요.")) == "비중축소"
    assert brief._conclusion(_result(sentence="20일선 회복을 확인하세요.")).endswith("20일선 회복을 확인하세요.")


def test_pick_news_skips_similarly_named_company():
    def item(title):
        return SimpleNamespace(title=title, url="https://example.com/a")

    response = SimpleNamespace(success=True, results=[item("현대차證, 목표가 하향"), item("현대차 신차 공개")])
    assert brief.pick_news([None, response], "현대차") == ("현대차 신차 공개", "https://example.com/a")
    assert brief.pick_news([response], "삼성전자") is None


def test_chunks_never_contain_only_page_marker():
    body = "## 종목\n\n" + "\n\n".join(["### 소제목\n" + "가" * 300] * 12)
    chunks = chunk_content_by_max_words(f"# 제목\n\n---\n\n{body}\n\n---\n\n끝", 2000, add_page_marker=True)
    assert all(chunk.rsplit("📄", 1)[0].strip() for chunk in chunks)
