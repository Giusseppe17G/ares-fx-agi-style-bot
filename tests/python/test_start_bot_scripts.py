"""The double-click launcher and the scripts it chains (static checks; no Windows needed)."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]


def test_the_launcher_updates_and_runs_the_master_script_with_windows_line_endings():
    raw = (ROOT / "INICIAR_BOT.bat").read_bytes()
    assert b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b"")
    text = raw.decode("ascii")
    assert "git pull --ff-only" in text and r"scripts\start_bot.ps1" in text and "pause" in text


def test_every_script_the_master_script_calls_exists():
    text = (ROOT / "scripts" / "start_bot.ps1").read_text(encoding="ascii")
    for name in re.findall(r'"([a-z_]+\.ps1)"', text):
        assert (ROOT / "scripts" / name).is_file(), name


def test_the_master_script_never_unlocks_a_real_account():
    text = (ROOT / "scripts" / "start_bot.ps1").read_text(encoding="ascii")
    assert "DEMO_ONLY=True" in text and "LIVE_TRADING_APPROVED=False" in text
    assert "LIVE_TRADING_APPROVED=True" not in text and "DEMO_ONLY=False" not in text
    assert text.index('"Cuenta es demo"') < text.index('"enable-demo"')


def test_the_routine_starts_mt5_when_it_is_closed():
    text = (ROOT / "scripts" / "run_forward_tracking.ps1").read_text(encoding="ascii")
    assert "mt5_helpers.ps1" in text and "wait-mt5" in text
    assert "EnableAlgoTrading" not in text  # the unattended path never turns Algo Trading on
    helpers = (ROOT / "scripts" / "mt5_helpers.ps1").read_text(encoding="ascii")
    plain = helpers.index("if (-not $EnableAlgoTrading)")
    assert plain < helpers.index("Enabled=1") and plain < helpers.index("/config:")


def test_algo_trading_is_turned_on_only_after_the_account_is_verified_demo():
    text = (ROOT / "scripts" / "start_bot.ps1").read_text(encoding="ascii")
    enable = text.index("-EnableAlgoTrading")
    assert text.index('Test-Check $checks "Cuenta es demo"') < enable
    assert text.index('"Cuenta es demo"', enable) > enable  # checked again after the restart
