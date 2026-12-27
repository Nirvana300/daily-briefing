# -*- coding: utf-8 -*-
"""아침 브리핑 워크플로와 실행 스크립트의 약속을 확인한다 (네트워크 사용 안 함)."""
import importlib.util
import logging
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github/workflows"


def _load(name):
    # BaseLoader: 'on'을 True로 바꾸지 않는다.
    return yaml.load((WORKFLOWS / name).read_text(encoding="utf-8"), Loader=yaml.BaseLoader)


@pytest.fixture
def runner():
    spec = importlib.util.spec_from_file_location("run_morning_brief", ROOT / "scripts/run_morning_brief.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_briefings_run_only_from_the_button():
    assert set(_load("morning-brief.yml")["on"]) == {"workflow_dispatch"}
    assert set(_load("00-daily-analysis.yml")["on"]) == {"workflow_dispatch"}


def test_private_values_come_only_from_secrets_and_nothing_is_uploaded():
    steps = _load("morning-brief.yml")["jobs"]["brief"]["steps"]
    env = steps[-1]["env"]
    for name in ("GEMINI_API_KEY", "DISCORD_WEBHOOK_URL", "STOCK_LIST"):
        assert env[name] == f"${{{{ secrets.{name} }}}}"
    assert not any("upload-artifact" in step.get("uses", "") for step in steps)


def test_failure_notice_is_a_separate_job_with_run_link():
    job = _load("morning-brief.yml")["jobs"]["notify-failure"]
    assert job["needs"] == "brief"
    assert job["if"] == "${{ always() && needs.brief.result != 'success' }}"
    assert job["steps"][0]["env"]["RUN_URL"].endswith("/actions/runs/${{ github.run_id }}")


def test_missing_secret_fails_and_names_it(runner, monkeypatch, capsys):
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "x")
    monkeypatch.delenv("STOCK_LIST", raising=False)
    assert runner.main() == 1
    assert "STOCK_LIST" in capsys.readouterr().out


def test_public_log_keeps_error_kind_but_not_the_message(runner):
    handler = runner.SafeErrors()
    handler.emit(logging.LogRecord(
        "src.x", logging.ERROR, "x.py", 7, "005930.KS 삼성전자 ReadTimeout 429 webhooks/1/secret", (), None))
    assert handler.lines == ["ERROR src.x:7 ReadTimeout HTTP 429"]
