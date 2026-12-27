# -*- coding: utf-8 -*-
"""
디스코드용 "한 장 아침 브리핑".

긴 분석은 보고서 파일에 남기고, 디스코드에는 휴대폰 한 화면 분량만 보낸다.
숫자는 모두 Yahoo Finance 일봉에서 계산하며, 못 받았거나 마지막 거래일 값이 아니면
추정하지 않고 "확인 못 함"으로 적는다.
"""
import logging
import re
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Tuple

import pandas as pd

from src.core.trading_calendar import get_effective_trading_date
from src.services.market_symbol_utils import get_suffix_market

logger = logging.getLogger(__name__)

UNKNOWN = "확인 못 함"
SHORT_DAYS = 35
SWING_DAYS = 120
LEVEL_DAYS = 20
MAX_CONCLUSION_CHARS = 60
MAX_TITLE_CHARS = 45

STANCE_INDICES = (("코스피", "^KS11", "kr"), ("코스닥", "^KQ11", "kr"), ("나스닥", "^IXIC", "us"))
US_INDICES = (("S&P500", "^GSPC"), ("나스닥", "^IXIC"), ("필라델피아 반도체", "^SOX"))
RULE_LINE = (
    f"-# 규칙: 지수가 {SHORT_DAYS}일 평균 가격보다 위면 단기 ✓, "
    f"{SWING_DAYS}일 평균 가격보다 위면 스윙 ✓, 아래면 ✗"
)


class Peer(NamedTuple):
    symbol: str
    name: str
    reason: str


# 관심종목을 늘리면 여기에 짝꿍도 추가한다. 없는 종목은 "짝꿍 미지정"으로 나온다.
PEERS: Dict[str, Peer] = {
    "005930.KS": Peer("MU", "마이크론", "같은 메모리 반도체 회사"),
    "000660.KS": Peer("MU", "마이크론", "D램·HBM 맞수"),
    "005380.KS": Peer("GM", "GM", "미국에서 겨루는 완성차 회사"),
}


def _load_daily(symbol: str) -> Optional[pd.DataFrame]:
    """배당 조정을 하지 않은 일봉. 증권사 앱의 평균 가격과 같은 기준이다."""
    import yfinance as yf

    return yf.Ticker(symbol).history(period="1y", auto_adjust=False)


class _Prices:
    """같은 종목을 두 번 받지 않도록 한 번의 브리핑 동안만 보관한다."""

    def __init__(self) -> None:
        self._frames: Dict[str, Optional[pd.DataFrame]] = {}

    def get(self, symbol: str, market: str) -> Optional[pd.DataFrame]:
        if symbol not in self._frames:
            self._frames[symbol] = self._fetch(symbol, market)
        return self._frames[symbol]

    @staticmethod
    def _fetch(symbol: str, market: str) -> Optional[pd.DataFrame]:
        try:
            frame = _load_daily(symbol)
            if frame is None or frame.empty:
                raise ValueError("빈 데이터")
            frame = frame.dropna(subset=["Close"])
            # 장중 값은 빼고, 마지막으로 끝난 거래일까지만 쓴다.
            expected = get_effective_trading_date(market)
            dates = [stamp.date() for stamp in frame.index]
            frame = frame[[day <= expected for day in dates]]
            if frame.empty or frame.index[-1].date() != expected:
                raise ValueError(f"마지막 거래일({expected}) 값이 없음")
            return frame
        except Exception as exc:
            logger.warning("[아침 브리핑] %s 시세 확인 못 함: %s", symbol, exc)
            return None


def _above_average(frame: Optional[pd.DataFrame], days: int) -> str:
    if frame is None or len(frame) < days:
        return UNKNOWN
    closes = frame["Close"]
    return "✓" if float(closes.iloc[-1]) > float(closes.tail(days).mean()) else "✗"


def _change_text(frame: Optional[pd.DataFrame]) -> str:
    if frame is None or len(frame) < 2:
        return UNKNOWN
    previous, last = (float(value) for value in frame["Close"].iloc[-2:])
    return f"{(last / previous - 1) * 100:+.2f}%"


def _price_text(value: float, market: str) -> str:
    return f"{value:,.0f}원" if market == "kr" else f"{value:,.2f}"


def _levels_line(frame: Optional[pd.DataFrame], market: str) -> str:
    average = high = UNKNOWN
    if frame is not None and len(frame) >= LEVEL_DAYS:
        recent = frame.tail(LEVEL_DAYS)
        average = _price_text(float(recent["Close"].mean()), market)
        if not recent["High"].isna().any():
            high = _price_text(float(recent["High"].max()), market)
    return f"오늘 볼 가격: 20일 평균 {average} · 20일 최고 {high}"


def _clip(text: str, limit: int) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _conclusion(result: Any) -> str:
    """AI 결론. 받아 온 값인지 확인할 수 없는 가격·퍼센트가 섞이면 문장은 빼고 의견만 쓴다."""
    advice = str(getattr(result, "operation_advice", "") or "").strip()
    dashboard = getattr(result, "dashboard", None) or {}
    core = dashboard.get("core_conclusion") or {}
    sentence = str(core.get("one_sentence") or "").strip()
    if re.search(r"\d\s*(?:원|%|달러|배|조|억)|\d[\d,.]{3,}", sentence):
        sentence = ""
    if not getattr(result, "success", True):
        advice = sentence = ""
    return _clip(" — ".join(part for part in (advice, sentence) if part) or UNKNOWN, MAX_CONCLUSION_CHARS)


def pick_news(responses: Iterable[Any], stock_name: str) -> Optional[Tuple[str, str]]:
    """AI 분석에 실제로 넣은 뉴스 중, 제목에 회사 이름이 있는 첫 기사를 고른다."""
    # "현대차증권"처럼 이름만 겹치는 다른 회사는 제외한다.
    name = re.compile(re.escape(stock_name) + r"(?!\s*(?:증권|證))", re.IGNORECASE)
    for response in responses:
        if not response or not getattr(response, "success", False):
            continue
        for item in response.results:
            url = str(item.url or "")
            if name.search(item.title or "") and re.fullmatch(r"https?://[^\s<>]+", url):
                return item.title, url
    return None


def _news_line(news: Optional[Tuple[str, str]]) -> str:
    if not news:
        return f"📰 {UNKNOWN}"
    title = _clip(news[0], MAX_TITLE_CHARS).replace("[", "［").replace("]", "］")
    # <>로 감싸면 디스코드가 큰 미리보기 카드를 붙이지 않는다.
    return f"📰 [{title}](<{news[1]}>)"


def build_morning_brief(
    results: List[Any],
    news_by_code: Optional[Dict[str, Tuple[str, str]]] = None,
) -> str:
    prices = _Prices()
    news_by_code = news_by_code or {}

    stance = " · ".join(
        f"{name} 단기 {_above_average(frame, SHORT_DAYS)} 스윙 {_above_average(frame, SWING_DAYS)}"
        for name, frame in ((name, prices.get(symbol, market)) for name, symbol, market in STANCE_INDICES)
    )
    us_frames = [(name, prices.get(symbol, "us")) for name, symbol in US_INDICES]
    us_day = next((frame.index[-1] for _, frame in us_frames if frame is not None), None)
    us_label = f" ({us_day.month}/{us_day.day} 마감)" if us_day is not None else ""
    us_text = " · ".join(f"{name} {_change_text(frame)}" for name, frame in us_frames)

    lines = [f"**오늘 자세** {stance}", f"**지난밤 미국**{us_label} {us_text}"]
    for result in results:
        code = str(result.code).upper()
        market = get_suffix_market(code) or "us"
        peer = PEERS.get(code)
        peer_line = (
            f"짝꿍 {peer.name} {_change_text(prices.get(peer.symbol, 'us'))} ({peer.reason})"
            if peer
            else "짝꿍 미지정"
        )
        lines += [
            "",
            f"**{result.name}** {_conclusion(result)}",
            _levels_line(prices.get(code, market), market),
            peer_line,
            _news_line(news_by_code.get(result.code)),
        ]
    return "\n".join(lines + ["", RULE_LINE])
