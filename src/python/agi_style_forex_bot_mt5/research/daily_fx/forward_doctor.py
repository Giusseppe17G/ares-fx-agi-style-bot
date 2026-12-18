"""One-command health check and demo activation for the forward value book.

    python -m agi_style_forex_bot_mt5.research.daily_fx.forward_doctor check \\
        --project C:\\ares-fx-agi-style-bot --config C:\\ares-config\\bot.ini

    python -m agi_style_forex_bot_mt5.research.daily_fx.forward_doctor enable-demo \\
        --config C:\\ares-config\\bot.ini

``check`` answers "why did the bot not trade?" in one screen. It looks at the
configuration, the MT5 terminal and account, the age of the D1 prices, the
last routine and its demo step, the paper trades and the demo positions, and
prints what to fix, in order. It only reads; it never sends an order.

``wait-mt5`` waits until a freshly started terminal answers with a logged-in
account. ``check --telegram`` also sends the diagnosis to Telegram.

``enable-demo`` writes ``DEMO_EXECUTION_ENABLED=True`` and adds the connected
login to ``ALLOWED_ACCOUNT_LOGINS``. It refuses unless the configuration keeps
``DEMO_ONLY=True`` and ``LIVE_TRADING_APPROVED=False`` and the terminal is
logged in to a demo account. The file is backed up first. The release gate
(``demo_release_gate``) still checks everything again before every order.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import sys
import time
from typing import Any, Callable, Sequence

from ...config import load_config
from ...execution.release_policy import ACCOUNT_TRADE_MODE_DEMO
from ...execution.value_demo_executor import MAGIC, load_symbol_map

SYMBOLS = ("AUDUSD", "USDCAD", "USDCHF", "USDDKK", "GBPUSD", "USDJPY", "USDNOK", "NZDUSD", "USDSEK")
PLAN_FILE = Path("docs/research/daily_fx_value_forward_v1/plan.json")
MAX_PRICE_AGE_DAYS = 4  # a Friday bar is still current on Monday and Tuesday
MAX_ROUTINE_AGE_HOURS = 30  # the task runs every day
TELEGRAM_LIMIT = 3900  # Telegram refuses messages over 4096 characters
TIMEFRAME_D1 = 16408  # MetaTrader5.TIMEFRAME_D1
WAIT_REASONS = ("LEVELS_INVALID", "SPREAD_TOO_WIDE")  # retried by the next routine


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str
    fix: str = ""


def _hours_since(stamp: str, now: datetime) -> float | None:
    try:
        moment = datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return (now - moment).total_seconds() / 3600.0


def check_config(config_path: Path) -> tuple[list[Check], Any]:
    try:
        config = load_config(config_path)
    except (OSError, ValueError) as error:
        return [Check("Configuración", False, f"{type(error).__name__}: {error}",
                      "Corrige el archivo de configuración (DEMO_ONLY=True).")], None
    checks = [Check("Configuración", True, f"{config_path} (DEMO_ONLY=True)")]
    checks.append(Check(
        "Ejecución demo activada", config.demo_execution_enabled,
        "DEMO_EXECUTION_ENABLED=True" if config.demo_execution_enabled else "DEMO_EXECUTION_ENABLED falta o es False",
        "" if config.demo_execution_enabled else "Ejecuta scripts\\enable_demo_trading.ps1"))
    checks.append(Check(
        "Cuenta demo autorizada", bool(config.allowed_account_logins),
        f"ALLOWED_ACCOUNT_LOGINS={','.join(map(str, config.allowed_account_logins)) or '(vacío)'}",
        "" if config.allowed_account_logins else "Ejecuta scripts\\enable_demo_trading.ps1"))
    return checks, config


def check_mt5(client: Any, config: Any, symbol_map: dict[str, str], now: datetime) -> list[Check]:
    if client is None:
        return [Check("MT5", False, "el paquete MetaTrader5 no está instalado en el .venv",
                      "Ejecuta scripts\\windows_setup.ps1")]
    if not client.initialize():
        return [Check("MT5", False, f"no conecta: {client.last_error()}",
                      "Abre MetaTrader 5 e inicia sesión en la cuenta demo; deja el terminal abierto.")]
    try:
        account, terminal = client.account_info(), client.terminal_info()
        if account is None or terminal is None:
            return [Check("MT5", False, "terminal abierto pero sin cuenta conectada",
                          "Inicia sesión en la cuenta demo en MetaTrader 5.")]
        demo = getattr(account, "trade_mode", None) == int(getattr(client, "ACCOUNT_TRADE_MODE_DEMO",
                                                                    ACCOUNT_TRADE_MODE_DEMO))
        checks = [Check("MT5 conectado", True, f"cuenta {account.login} en {getattr(account, 'server', '?')}"),
                  Check("Cuenta es demo", demo, f"trade_mode={getattr(account, 'trade_mode', None)}",
                        "" if demo else "El bot solo opera en cuentas DEMO. Conecta una cuenta demo.")]
        if config is not None:
            listed = account.login in config.allowed_account_logins
            checks.append(Check("Login en la lista", listed, f"login {account.login}",
                                "" if listed else "Ejecuta scripts\\enable_demo_trading.ps1"))
        algo = getattr(terminal, "trade_allowed", False) is True
        checks.append(Check("Algo Trading encendido", algo, "botón Algo Trading de MT5",
                            "" if algo else "Pulsa el botón 'Algo Trading' en MT5 (debe quedar en verde)."))
        expert = getattr(account, "trade_allowed", False) is True and getattr(account, "trade_expert", True) is True
        checks.append(Check("Cuenta permite robots", expert, "trade_allowed y trade_expert",
                            "" if expert else "El broker no permite trading automático en esta cuenta."))
        checks.append(_check_prices(client, symbol_map, now))
        own = [position for position in (client.positions_get() or ()) if int(position.magic) == MAGIC]
        detail = " · ".join(f"{'BUY' if int(p.type) == 0 else 'SELL'} {p.symbol} {p.volume} "
                            f"(P/L {float(getattr(p, 'profit', 0.0)):.2f})" for p in own) or "ninguna"
        checks.append(Check("Posiciones demo del bot", True, f"{len(own)}: {detail}"))
        return checks
    finally:
        client.shutdown()


def _check_prices(client: Any, symbol_map: dict[str, str], now: datetime) -> Check:
    stale = []
    for symbol in SYMBOLS:
        broker = symbol_map.get(symbol, symbol)
        client.symbol_select(broker, True)
        rates = client.copy_rates_from_pos(broker, TIMEFRAME_D1, 0, 1)
        if rates is None or len(rates) == 0:
            stale.append(f"{broker} (sin datos)")
            continue
        age = (now.timestamp() - float(rates[-1]["time"])) / 86400.0
        if age > MAX_PRICE_AGE_DAYS:
            stale.append(f"{broker} ({age:.0f} días)")
    if stale:
        return Check("Precios D1 al día", False, "atrasados: " + ", ".join(stale),
                     "En MT5 abre un gráfico D1 de cada par atrasado (Archivo > Nuevo gráfico) y espera a que cargue.")
    return Check("Precios D1 al día", True, "los 9 pares")


def check_routine(runtime: Path, now: datetime) -> list[Check]:
    runs = sorted((runtime / "runs").glob("routine-*.json")) if (runtime / "runs").is_dir() else []
    if not runs:
        return [Check("Última rutina", False, "la rutina nunca se ejecutó",
                      "Ejecuta scripts\\enable_demo_trading.ps1 (registra la tarea diaria y la ejecuta).")]
    try:
        summary = json.loads(runs[-1].read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        return [Check("Última rutina", False, f"{runs[-1].name} ilegible: {error}", "Vuelve a ejecutar la rutina.")]
    hours = _hours_since(summary.get("started_at_utc", ""), now)
    recent = hours is not None and hours <= MAX_ROUTINE_AGE_HOURS
    ran = f"{summary.get('started_at_utc', '?')[:16]} UTC (hace {hours:.0f} h)" if hours is not None else "?"
    checks = [Check("Rutina reciente", recent, ran,
                    "" if recent else "La tarea programada no está corriendo: ejecuta scripts\\enable_demo_trading.ps1 "
                    "y deja la sesión de Windows abierta (MT5 la necesita).")]
    code = summary.get("exit_code")
    alerts = ", ".join(summary.get("alerts", [])) or "ninguna"
    checks.append(Check("Rutina sin errores", code == 0, f"código {code} · alertas: {alerts}",
                        "" if code == 0 else f"Mira el detalle en {runs[-1]}"))
    report = summary.get("report", {})
    if "open" in report:
        checks.append(Check("Libro en papel", True, f"{report['open']} posiciones abiertas · datos hasta "
                                                    f"{report.get('through_day')}"))
    demo = summary.get("steps", {}).get("demo")
    if demo is None:
        checks.append(Check("Paso demo", False, "la rutina no ejecutó el paso demo",
                            "Activa la demo (scripts\\enable_demo_trading.ps1) y corrige los fallos de arriba."))
    else:
        problems = [item.get("reason", "") for item in demo.get("failed", []) + demo.get("skipped", [])]
        # A paper trade left out for a limit or a missing symbol needs attention; a price beyond the levels or a
        # wide spread only waits for the next run, and a position the bot does not own is left alone.
        blocked = [item for item in demo.get("skipped", []) if "trade_id" in item
                   and not str(item.get("reason", "")).startswith(WAIT_REASONS)]
        ok = bool(demo.get("released")) and not demo.get("failed") and not blocked
        detail = (f"{demo.get('code')}: {demo.get('detail', '')} · abiertas {len(demo.get('opened', []))} · "
                  f"cerradas {len(demo.get('closed', []))}" + (f" · avisos: {'; '.join(problems)[:300]}"
                                                               if problems else ""))
        checks.append(Check("Paso demo", ok, detail, "" if ok else "Corrige el motivo indicado y vuelve a ejecutar."))
    return checks


def run_checks(project: Path, config_path: Path, worktree: Path, client: Any,
               now: datetime | None = None) -> list[Check]:
    now = now or datetime.now(timezone.utc)
    checks, config = check_config(config_path)
    has_plan = (worktree / PLAN_FILE).is_file()
    checks.append(Check("Worktree congelado", has_plan, str(worktree),
                        "" if has_plan else "Crea el worktree (docs\\COMANDOS_SEGUIMIENTO.md, paso 1)."))
    telegram = bool(os.environ.get("TELEGRAM_BOT_TOKEN")) and bool(os.environ.get("TELEGRAM_CHAT_ID"))
    checks.append(Check("Telegram configurado", telegram, "TELEGRAM_BOT_TOKEN y TELEGRAM_CHAT_ID",
                        "" if telegram else "setx TELEGRAM_BOT_TOKEN ... y setx TELEGRAM_CHAT_ID ..., luego cierra "
                        "sesión y vuelve a entrar."))
    symbol_map = load_symbol_map(project / "data" / "runtime" / "symbol_map_forward.json")
    checks += check_mt5(client, config, symbol_map, now)
    checks += check_routine(project / "data" / "runtime" / "forward", now)
    return checks


def render(checks: Sequence[Check]) -> str:
    lines = ["=== Diagnóstico del bot (cuenta DEMO) ==="]
    lines += [f"[{'OK ' if check.ok else 'MAL'}] {check.name}: {check.detail}" for check in checks]
    fixes = [check.fix for check in checks if not check.ok and check.fix]
    unique = list(dict.fromkeys(fixes))
    if unique:
        lines.append("")
        lines.append("Qué hacer, en este orden:")
        lines += [f"  {number}. {fix}" for number, fix in enumerate(unique, 1)]
    else:
        lines.append("")
        lines.append("Todo en orden. Si no hay operaciones nuevas es porque la estrategia no cambió de posición: "
                     "rebalancea cada 21 días hábiles.")
    return "\n".join(lines)


def send_report(text: str, project: Path, notifier: Any | None = None) -> str:
    """Send the diagnosis to Telegram (once per run); returns the delivery status."""

    if notifier is None:
        from ...telemetry.database import TelemetryDatabase
        from ...telemetry.telegram_notifier import TelegramNotifier

        notifier = TelegramNotifier.from_env(
            database=TelemetryDatabase(project / "data" / "sqlite" / "forward_telegram.sqlite3"), enabled=True)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d-%H%M%S")
    body = text if len(text) <= TELEGRAM_LIMIT else text[:TELEGRAM_LIMIT] + "\n(...)"
    return notifier.send_text(idempotency_key=f"forward:doctor:{stamp}", text="🩺 " + body).status


def wait_for_mt5(client: Any, timeout_seconds: float, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic) -> bool:
    """Wait until the terminal answers with a logged-in account (after starting MT5)."""

    if client is None:
        return False
    deadline = clock() + timeout_seconds
    while True:
        if client.initialize():
            try:
                if client.account_info() is not None:
                    return True
            finally:
                client.shutdown()
        if clock() >= deadline:
            return False
        sleep(5.0)


# --- enable-demo ----------------------------------------------------------------------------------------------


def set_config_values(path: Path, updates: dict[str, str]) -> str:
    """Replace or append ``KEY=value`` lines, keeping every other line as it was; returns the new text."""

    text = path.read_text(encoding="utf-8-sig")
    lines = text.splitlines()
    for key, value in updates.items():
        pattern = re.compile(rf"^\s*{re.escape(key)}\s*=", re.IGNORECASE)
        found = False
        for index, line in enumerate(lines):
            if pattern.match(line):
                lines[index] = f"{key}={value}"
                found = True
        if not found:
            lines.append(f"{key}={value}")
    return "\n".join(lines) + "\n"


def enable_demo(config_path: Path, client: Any, login: int | None = None) -> dict[str, Any]:
    config = load_config(config_path)  # refuses DEMO_ONLY=False or LIVE_TRADING_APPROVED=True
    if login is None:
        if client is None or not client.initialize():
            raise RuntimeError("MT5 no conecta: abre MetaTrader 5 con la cuenta demo, o pasa -Login")
        try:
            account = client.account_info()
            if account is None:
                raise RuntimeError("MT5 no tiene una cuenta conectada")
            demo = int(getattr(client, "ACCOUNT_TRADE_MODE_DEMO", ACCOUNT_TRADE_MODE_DEMO))
            if getattr(account, "trade_mode", None) != demo:
                raise RuntimeError(f"la cuenta {account.login} NO es demo; el bot solo opera en demo")
            login = int(account.login)
        finally:
            client.shutdown()
    logins = list(dict.fromkeys([*config.allowed_account_logins, int(login)]))
    backup = config_path.with_name(f"{config_path.name}.bak-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}")
    shutil.copy2(config_path, backup)
    new_text = set_config_values(config_path, {"DEMO_EXECUTION_ENABLED": "True",
                                               "ALLOWED_ACCOUNT_LOGINS": ",".join(map(str, logins))})
    config_path.write_text(new_text, encoding="utf-8")
    try:
        updated = load_config(config_path)
    except (OSError, ValueError):
        shutil.copy2(backup, config_path)
        raise
    return {"enabled": updated.demo_execution_enabled, "allowed_account_logins": list(updated.allowed_account_logins),
            "backup": str(backup)}


def _mt5_client() -> Any:
    try:
        import MetaTrader5  # only on the operator's Windows machine
    except ImportError:
        return None
    return MetaTrader5


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Health check and demo activation of the forward value book")
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="diagnose why the bot is or is not trading (read only)")
    check.add_argument("--project", type=Path, default=Path.cwd())
    check.add_argument("--worktree", type=Path)
    check.add_argument("--config", type=Path, required=True)
    check.add_argument("--json", action="store_true", help="print JSON instead of text")
    check.add_argument("--telegram", action="store_true", help="also send the diagnosis to Telegram")
    wait = commands.add_parser("wait-mt5", help="wait until MT5 answers with a logged-in account")
    wait.add_argument("--timeout", type=float, default=120.0)
    enable = commands.add_parser("enable-demo", help="turn on demo execution for the connected demo account")
    enable.add_argument("--config", type=Path, required=True)
    enable.add_argument("--login", type=int, help="demo login; by default the account connected in MT5")
    args = parser.parse_args(argv)
    if args.command == "check":
        project = args.project.resolve()
        worktree = (args.worktree or project.parent / "ares-forward-v1").resolve()
        checks = run_checks(project, args.config, worktree, _mt5_client())
        text = render(checks)
        print(json.dumps([asdict(item) for item in checks], ensure_ascii=False, indent=2) if args.json else text)
        if args.telegram:
            try:
                status = send_report(text, project)
            except Exception as error:  # the diagnosis on screen still stands
                status = f"{type(error).__name__}: {error}"
            print(f"Telegram: {status}", file=sys.stderr)
        return 0 if all(item.ok for item in checks) else 1
    if args.command == "wait-mt5":
        connected = wait_for_mt5(_mt5_client(), args.timeout)
        print(json.dumps({"mt5_connected": connected}))
        return 0 if connected else 3
    try:
        result = enable_demo(args.config, _mt5_client(), args.login)
    except (OSError, ValueError, RuntimeError) as error:
        print(json.dumps({"enabled": False, "error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
