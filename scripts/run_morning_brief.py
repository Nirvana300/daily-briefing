# -*- coding: utf-8 -*-
"""GitHub Actions에서 아침 브리핑을 한 번 돌리고, 하나라도 실패하면 1로 끝낸다.

main.py는 종목 일부나 디스코드 전송이 실패해도 0으로 끝나므로 여기서 직접 확인한다.
공개 저장소의 실행 기록은 다른 사람도 볼 수 있어, 자세한 출력은 임시 파일로 돌리고
종목·분석 내용·키가 섞이지 않는 실패 정보만 화면에 남긴다.
"""
import logging
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = ("GEMINI_API_KEY", "DISCORD_WEBHOOK_URL", "STOCK_LIST")


class SafeErrors(logging.Handler):
    """경고·오류의 위치, 오류 종류, HTTP 번호만 모은다. 메시지 원문은 남기지 않는다."""

    def __init__(self):
        super().__init__(logging.WARNING)
        self.lines = []

    def emit(self, record):
        try:
            text = record.getMessage()
        except Exception:
            text = ""
        kinds = re.findall(r"\b[A-Z][A-Za-z]*(?:Error|Exception|Timeout)\b", text)
        if record.exc_info and record.exc_info[0]:
            kinds.append(record.exc_info[0].__name__)
        kinds += [f"HTTP {code}" for code in re.findall(r"(?<![\d.,])(?:4\d\d|50[0-4])(?![\d.,])", text)]
        line = f"{record.levelname} {record.name}:{record.lineno} {' '.join(dict.fromkeys(kinds))}".rstrip()
        if line not in self.lines:
            self.lines.append(line)


def run_brief(force: bool, errors: logging.Handler) -> tuple[list[str], str]:
    """(실패 이유, 성공 문구)를 돌려준다."""
    sys.path.insert(0, str(ROOT))
    os.chdir(ROOT)
    import main as app
    from src.core.pipeline import StockAnalysisPipeline
    from src.notification import NotificationService
    from src.services.morning_brief import RULE_LINE

    # main.py가 로그 설정을 다시 하면 기존 handler를 지우므로 그 뒤에 붙인다.
    original_setup = app.setup_logging

    def setup_and_watch(*args, **kwargs):
        outcome = original_setup(*args, **kwargs)
        logging.getLogger().addHandler(errors)
        return outcome

    app.setup_logging = setup_and_watch
    logging.getLogger().addHandler(errors)
    seen = {"skipped": False, "expected": None, "done": 0, "sent": False, "brief": False}
    original_filter = app._compute_trading_day_filter
    original_run = StockAnalysisPipeline.run
    original_send = NotificationService.send_to_discord

    def watch_filter(*args, **kwargs):
        outcome = original_filter(*args, **kwargs)
        seen["skipped"] = outcome[2]
        return outcome

    def watch_run(self, stock_codes=None, *args, **kwargs):
        seen["expected"] = len(stock_codes or [])
        results = original_run(self, stock_codes, *args, **kwargs)
        seen["done"] = len(results or [])
        return results

    def watch_send(self, content, *args, **kwargs):
        seen["brief"] = RULE_LINE in content
        seen["sent"] = bool(original_send(self, content, *args, **kwargs))
        return seen["sent"]

    app._compute_trading_day_filter = watch_filter
    StockAnalysisPipeline.run = watch_run
    NotificationService.send_to_discord = watch_send

    sys.argv = ["main.py", "--no-market-review"] + (["--force-run"] if force else [])
    code = app.main()
    if code:
        return [f"프로그램이 오류로 끝남 (종료 코드 {code})"], ""
    if seen["skipped"]:
        return [], "쉬는 날이라 브리핑을 보내지 않았어요."

    reasons = []
    if not seen["expected"]:
        reasons.append("분석이 시작되지 않음 (STOCK_LIST 값을 확인하세요)")
    elif seen["done"] < seen["expected"]:
        reasons.append(f"종목 {seen['expected']}개 중 {seen['expected'] - seen['done']}개 분석 실패")
    if seen["done"] and not seen["sent"]:
        reasons.append("디스코드 전송 실패")
    elif seen["done"] and not seen["brief"]:
        reasons.append("한 장 브리핑을 만들지 못해 다른 형식으로 보냄")
    return reasons, f"종목 {seen['done']}개 브리핑을 디스코드로 보냈어요."


def main() -> int:
    missing = [name for name in REQUIRED if not os.environ.get(name, "").strip()]
    if missing:
        print(f"::error::실패: GitHub Secrets에 {', '.join(missing)} 값이 없어요.")
        return 1

    errors = SafeErrors()
    done = ""
    log_path = Path(tempfile.gettempdir()) / "morning_brief.log"
    sys.stdout.flush()
    sys.stderr.flush()
    screen = os.dup(1), os.dup(2)
    with open(log_path, "wb") as log:
        os.dup2(log.fileno(), 1)
        os.dup2(log.fileno(), 2)
        try:
            reasons, done = run_brief(os.environ.get("FORCE_RUN") == "true", errors)
        except (Exception, SystemExit) as exc:
            reasons = [f"실행 중 오류 ({type(exc).__name__})"]
        finally:
            sys.stdout.flush()
            sys.stderr.flush()
            os.dup2(screen[0], 1)
            os.dup2(screen[1], 2)

    if not reasons:
        print(done)
        return 0
    for reason in reasons:
        print(f"::error::실패: {reason}")
    print("실행 중 나온 경고와 오류 (종목과 내용은 가림):")
    print("\n".join(errors.lines[-40:]) or "없음")
    return 1


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    os._exit(code)  # 남은 백그라운드 스레드가 가린 출력을 화면에 쓰지 못하게 바로 끝낸다.
