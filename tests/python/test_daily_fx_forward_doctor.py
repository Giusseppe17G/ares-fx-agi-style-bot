"""The one-command health check and demo activation (fake MT5 client, no terminal, no network)."""
from datetime import datetime, timezone
import json
from types import SimpleNamespace

import pytest

from agi_style_forex_bot_mt5.config import load_config
from agi_style_forex_bot_mt5.execution.value_demo_executor import MAGIC
from agi_style_forex_bot_mt5.research.daily_fx import forward_doctor
from agi_style_forex_bot_mt5.research.daily_fx.forward_doctor import (enable_demo, render, run_checks,
                                                                      set_config_values)
from test_value_demo_executor import LOGIN, FakeMT5

NOW = datetime(2026, 12, 14, 12, tzinfo=timezone.utc)


class DoctorMT5(FakeMT5):
    def __init__(self, *args, connects=True, stale_symbol=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.connects, self.stale_symbol, self.shut = connects, stale_symbol, False
        self.account.server = "MetaQuotes-Demo"

    def initialize(self):
        return self.connects

    def shutdown(self):
        self.shut = True

    def copy_rates_from_pos(self, symbol, timeframe, start, count):
        age = 30.0 if symbol == self.stale_symbol else 1.0
        return [{"time": NOW.timestamp() - age * 86400.0}]


def _project(tmp_path, config_text, routine=None):
    project, worktree = tmp_path / "project", tmp_path / "worktree"
    (worktree / forward_doctor.PLAN_FILE).parent.mkdir(parents=True)
    (worktree / forward_doctor.PLAN_FILE).write_text("{}")
    runs = project / "data" / "runtime" / "forward" / "runs"
    runs.mkdir(parents=True)
    if routine is not None:
        (runs / "routine-20261214-100000.json").write_text(json.dumps(routine))
    config = tmp_path / "bot.ini"
    config.write_text(config_text)
    return project, worktree, config


def _good_routine():
    return {"started_at_utc": "2026-12-14T10:00:00+00:00", "exit_code": 0, "alerts": [],
            "report": {"open": 5, "through_day": "2026-12-11"},
            "steps": {"demo": {"released": True, "code": "DEMO_RELEASED", "detail": "ok", "opened": [{}],
                               "closed": [], "failed": [], "skipped": []}}}


@pytest.fixture(autouse=True)
def _telegram(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "x")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "1")


def test_a_healthy_bot_reports_every_check_ok(tmp_path):
    project, worktree, config = _project(
        tmp_path, f"DEMO_EXECUTION_ENABLED=True\nALLOWED_ACCOUNT_LOGINS={LOGIN}\n", _good_routine())
    client = DoctorMT5()
    client.positions[7] = SimpleNamespace(ticket=7, symbol="USDJPY", type=1, volume=0.1, magic=MAGIC, profit=12.5)
    checks = run_checks(project, config, worktree, client, NOW)
    assert all(check.ok for check in checks), render(checks)
    assert client.shut
    text = render(checks)
    assert "SELL USDJPY 0.1" in text and "Todo en orden" in text


def test_the_usual_reasons_for_no_trades_are_named_with_their_fix(tmp_path):
    project, worktree, config = _project(tmp_path, "MT5_SERVER_TIME=NY_CLOSE\n")
    checks = {check.name: check for check in run_checks(project, config, worktree,
                                                        DoctorMT5(algo=False, stale_symbol="USDCAD"), NOW)}
    assert not checks["Ejecución demo activada"].ok and "enable_demo_trading" in checks["Ejecución demo activada"].fix
    assert not checks["Login en la lista"].ok
    assert not checks["Algo Trading encendido"].ok
    assert not checks["Precios D1 al día"].ok and "USDCAD" in checks["Precios D1 al día"].detail
    assert not checks["Última rutina"].ok


def test_a_real_account_or_a_closed_terminal_is_reported(tmp_path):
    project, worktree, config = _project(tmp_path, "MT5_SERVER_TIME=NY_CLOSE\n", _good_routine())
    real = {check.name: check for check in run_checks(project, config, worktree, DoctorMT5(trade_mode=2), NOW)}
    assert not real["Cuenta es demo"].ok
    closed = {check.name: check for check in run_checks(project, config, worktree, DoctorMT5(connects=False), NOW)}
    assert not closed["MT5"].ok and "Abre MetaTrader 5" in closed["MT5"].fix
    missing = {check.name: check for check in run_checks(project, config, worktree, None, NOW)}
    assert not missing["MT5"].ok


def test_an_old_or_failed_routine_and_a_blocked_demo_step_are_reported(tmp_path):
    routine = {**_good_routine(), "started_at_utc": "2026-12-01T10:00:00+00:00", "exit_code": 2,
               "alerts": ["PRICES_STALE"],
               "steps": {"demo": {"released": False, "code": "ALGO_TRADING_DISABLED", "detail": "x",
                                  "opened": [], "closed": [], "failed": [], "skipped": []}}}
    project, worktree, config = _project(tmp_path, "MT5_SERVER_TIME=NY_CLOSE\n", routine)
    checks = {check.name: check for check in run_checks(project, config, worktree, DoctorMT5(), NOW)}
    assert not checks["Rutina reciente"].ok
    assert not checks["Rutina sin errores"].ok and "PRICES_STALE" in checks["Rutina sin errores"].detail
    assert not checks["Paso demo"].ok and "ALGO_TRADING_DISABLED" in checks["Paso demo"].detail


def test_set_config_values_replaces_or_appends_and_keeps_other_lines(tmp_path):
    path = tmp_path / "bot.ini"
    path.write_text("MT5_SERVER_TIME=NY_CLOSE\ndemo_execution_enabled = False\n# note\n")
    text = set_config_values(path, {"DEMO_EXECUTION_ENABLED": "True", "ALLOWED_ACCOUNT_LOGINS": "1"})
    assert text == "MT5_SERVER_TIME=NY_CLOSE\nDEMO_EXECUTION_ENABLED=True\n# note\nALLOWED_ACCOUNT_LOGINS=1\n"


def test_enable_demo_writes_the_connected_demo_login_and_keeps_a_backup(tmp_path):
    path = tmp_path / "bot.ini"
    path.write_text("MT5_SERVER_TIME=NY_CLOSE\nALLOWED_ACCOUNT_LOGINS=111\n")
    result = enable_demo(path, DoctorMT5())
    config = load_config(path)
    assert config.demo_execution_enabled and config.allowed_account_logins == (111, LOGIN)
    assert result["enabled"] and "ALLOWED_ACCOUNT_LOGINS=111" in open(result["backup"]).read()
    enable_demo(path, DoctorMT5())  # idempotent
    assert load_config(path).allowed_account_logins == (111, LOGIN)


def test_enable_demo_refuses_a_real_account_or_an_unsafe_config(tmp_path):
    path = tmp_path / "bot.ini"
    path.write_text("MT5_SERVER_TIME=NY_CLOSE\n")
    with pytest.raises(RuntimeError, match="NO es demo"):
        enable_demo(path, DoctorMT5(trade_mode=2))
    with pytest.raises(RuntimeError, match="MT5 no conecta"):
        enable_demo(path, DoctorMT5(connects=False))
    assert load_config(path).demo_execution_enabled is False
    path.write_text("DEMO_ONLY=False\n")
    with pytest.raises(ValueError):
        enable_demo(path, DoctorMT5())
    assert path.read_text() == "DEMO_ONLY=False\n"


def test_the_cli_exits_non_zero_while_something_needs_fixing(tmp_path, monkeypatch, capsys):
    project, worktree, config = _project(tmp_path, "MT5_SERVER_TIME=NY_CLOSE\n")
    monkeypatch.setattr(forward_doctor, "_mt5_client", lambda: DoctorMT5())
    code = forward_doctor.main(["check", "--project", str(project), "--worktree", str(worktree),
                                "--config", str(config)])
    assert code == 1 and "Qué hacer" in capsys.readouterr().out
    assert forward_doctor.main(["enable-demo", "--config", str(config)]) == 0
    assert load_config(config).demo_execution_enabled


@pytest.mark.parametrize("skipped, ok", [
    ([{"trade_id": "t", "reason": "MAX_OPEN_RISK"}], False),
    ([{"trade_id": "t", "reason": "SYMBOL_UNAVAILABLE"}], False),
    ([{"trade_id": "t", "reason": "SPREAD_TOO_WIDE"}], True),
    ([{"trade_id": "t", "reason": "LEVELS_INVALID: the price is beyond"}], True),
    ([{"ticket": 9, "symbol": "EURUSD", "reason": "UNKNOWN_POSITION: left untouched"}], True),
])
def test_a_paper_trade_the_demo_left_out_is_reported_unless_it_only_waits(tmp_path, skipped, ok):
    routine = _good_routine()
    routine["steps"]["demo"]["skipped"] = skipped
    project, worktree, config = _project(
        tmp_path, f"DEMO_EXECUTION_ENABLED=True\nALLOWED_ACCOUNT_LOGINS={LOGIN}\n", routine)
    checks = {check.name: check for check in run_checks(project, config, worktree, DoctorMT5(), NOW)}
    assert checks["Paso demo"].ok is ok


def test_wait_for_mt5_returns_once_the_account_answers_or_gives_up():
    client = DoctorMT5(connects=False)
    ticks = iter(range(0, 1000, 5))
    slept = []

    def sleep(seconds):
        slept.append(seconds)
        if len(slept) == 2:
            client.connects = True

    assert forward_doctor.wait_for_mt5(client, 60, sleep=sleep, clock=lambda: next(ticks)) and len(slept) == 2
    never = DoctorMT5(connects=False)
    assert not forward_doctor.wait_for_mt5(never, 20, sleep=lambda _: None, clock=lambda: next(ticks))
    assert not forward_doctor.wait_for_mt5(None, 20)


def test_the_diagnosis_can_go_to_telegram_once_and_trimmed(tmp_path):
    sent = []
    notifier = SimpleNamespace(send_text=lambda idempotency_key, text: sent.append((idempotency_key, text))
                               or SimpleNamespace(status="SENT"))
    assert forward_doctor.send_report("x" * 5000, tmp_path, notifier) == "SENT"
    key, text = sent[0]
    assert key.startswith("forward:doctor:") and len(text) < 4096 and text.endswith("(...)")
