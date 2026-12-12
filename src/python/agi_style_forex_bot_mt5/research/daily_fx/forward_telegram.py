"""Telegram messages of the forward paper tracking, in the style of a trading channel (research only).

From the rebuilt paper trades and the sealed record, this module writes:

- one message when the tracking starts, with the positions already open;
- one message per trade opened (pair, side, entry, stop loss, take-profit,
  risk);
- one message per trade closed (exit, pips, result, reason, duration);
- one summary per complete week:
  - the week's and the cumulative result, from the sealed returns (net of
    the study's costs);
  - trades closed, wins and losses, win rate and profit factor;
  - maximum drawdown and open positions;
  - the rule's status and the broker-swap coverage;
- one message per annual look and per final status;
- alerts with what to do when the routine stops.

Every message says it is paper and ends with the disclaimer (estimated
costs, not real money, not a recommendation). Each one has a stable key, so a
rerun never
repeats it: it is queued in the existing durable outbox and sent once.
Nothing here reads an account or sends an order.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import math
from pathlib import Path
import time
from typing import Any, Callable, Iterable, Sequence

import numpy as np
import pandas as pd

from .forward_trades import REASONS, PaperTrade, TradeBook

PAPER = "papel"
DISCLAIMER = "⚠️ Simulación en papel con costes estimados. No es dinero real ni una recomendación."
STATUS_TEXT = {
    "ONGOING": "EN CURSO",
    "CONFIRMED": "CONFIRMADA",
    "ABANDONED_FUTILITY": "ABANDONADA (sin resultados suficientes)",
    "ABANDONED_DRAWDOWN": "ABANDONADA (caída máxima alcanzada)",
    "ENDED_WITHOUT_CONFIRMATION": "TERMINADA SIN CONFIRMAR",
}
# What the operator should do when the routine stops, by refusal code.
ALERT_ACTIONS = {
    "PRICES_STALE": "Un par no se exportó esta vez. Repite la exportación y vuelve a correr.",
    "PRICES_TOO_SHORT": "Falta histórico diario: exporta con más --bars.",
    "PRICES_MISSING": "Falta el archivo de un par: añádelo a la Observación de mercado y exporta.",
    "FORWARD_HISTORY_CHANGED": "El bróker cambió datos antiguos o falta uno. No borres nada y avisa.",
    "PLAN_MISMATCH": "No se está ejecutando desde la copia fija del código. Vuelve a crearla.",
    "ENGINE_CHANGED": "No se está ejecutando desde la copia fija del código. Vuelve a crearla.",
    "INFLATION_BASE_CHANGED": "El cpi.csv no es el fijado. Vuelve a copiarlo.",
    "LEDGER_MISMATCH": "El ledger no corresponde a este plan. No lo borres y avisa.",
    "EXPORT_INCOMPLETE": "La exportación de MT5 no trajo los 9 pares. Revisa MT5 y repite.",
    "MT5_UNAVAILABLE": "MT5 no está disponible (terminal cerrado o sin sesión). Ábrelo y repite.",
    "INFLATION_FETCH_FAILED": "No se pudo descargar la inflación nueva. Se reintentará la próxima vez.",
    "WAITING_FOR_INFLATION": "Falta la inflación de un año nuevo. Se descargará cuando el Banco Mundial la publique.",
    "SWAP_CAPTURE_FAILED": "No se pudo capturar el swap. La cobertura del swap real baja; revisa el mapa de símbolos.",
    "RECORD_MISMATCH": "El informe no reproduce el registro sellado. No borres nada y avisa.",
    "TRADES_MISMATCH": "Las operaciones del informe no cuadran con el motor. El registro sigue válido; avisa.",
    "REPORT_FAILED": "No se pudo escribir el informe. El registro sigue válido; revisa la salida y avisa.",
    "WORKTREE_MISSING": "No está la copia fija del código (..\\ares-forward-v1). Vuelve a crearla.",
}


@dataclass(frozen=True)
class Message:
    key: str
    kind: str
    on: str  # yyyy-mm-dd, for ordering
    order: int
    text: str


def _pct(value: float, signed: bool = True) -> str:
    text = f"{value:+.2f}%" if signed else f"{value:.2f}%"
    return text.replace(".", ",")


def _number(value: float, digits: int = 2) -> str:
    return f"{value:.{digits}f}".replace(".", ",")


def _price(symbol: str, value: float | None) -> str:
    if value is None or not math.isfinite(value):
        return "-"
    return f"{value:.3f}" if symbol.endswith("JPY") else f"{value:.5f}"


def _day(text: str) -> str:
    stamp = pd.Timestamp(text)
    return f"{stamp.day:02d}-{stamp.month:02d}-{stamp.year}"


def _side(trade: PaperTrade) -> str:
    return "COMPRA" if trade.side == "BUY" else "VENTA"


def _icon(value: float) -> str:
    return "✅" if value > 0.005 else "❌" if value < -0.005 else "⚪"


def open_message(trade: PaperTrade) -> Message:
    icon = "🟢" if trade.side == "BUY" else "🔴"
    text = "\n".join([
        f"{icon} {_side(trade)} {trade.symbol} · {PAPER}",
        f"Entrada: {_price(trade.symbol, trade.open_price)}",
        f"Stop loss: {_price(trade.symbol, trade.stop_loss)} · Take profit: {_price(trade.symbol, trade.take_profit)}",
        f"Riesgo hasta el stop: {_number(trade.risk_percent)}% del capital (máximo 0,50%)",
        f"Abierta el {_day(trade.opened_on)} en el rebalanceo · estrategia valor real 5 años",
        DISCLAIMER,
    ])
    return Message(f"forward:open:{trade.trade_id}", "open", trade.opened_on, 2, text)


def close_message(trade: PaperTrade, forward_start: str) -> Message:
    days = (pd.Timestamp(trade.closed_on) - pd.Timestamp(trade.opened_on)).days
    entry = f"Entrada {_price(trade.symbol, trade.open_price)} ({_day(trade.opened_on)})"
    exit_ = f"Salida {_price(trade.symbol, trade.close_price)}"
    if trade.start_price is not None:
        since = f" desde el inicio del seguimiento ({_day(forward_start)})"
        move = (f"{entry} · al inicio {_price(trade.symbol, trade.start_price)} → {exit_} "
                f"({trade.pips:+.0f} pips desde el inicio)")
    else:
        since = ""
        move = f"{entry} → {exit_} ({trade.pips:+.0f} pips)"
    lines = [
        f"{_icon(trade.pnl_percent)} CERRADA {_side(trade)} {trade.symbol} · {REASONS[trade.reason]} · {PAPER}",
        move,
        f"Resultado{since}: {_pct(trade.pnl_percent)} del capital (bruto, antes de costes)",
        f"Duración: {days} días",
        DISCLAIMER,
    ]
    return Message(f"forward:close:{trade.trade_id}", "close", trade.closed_on, 1, "\n".join(lines))


def _rule_line(rule: dict[str, Any]) -> str:
    status = rule.get("status", "ONGOING")
    text = f"Regla: {STATUS_TEXT.get(status, status)}"
    if status == "ONGOING" and rule.get("next_look"):
        text += f" · próxima revisión {_day(rule['next_look'])}"
    return text


def _closed_stats(trades: Iterable[PaperTrade]) -> tuple[int, int, int, float | None, float | None]:
    results = [trade.pnl_percent for trade in trades]
    wins = [value for value in results if value > 0]
    losses = [value for value in results if value < 0]
    rate = 100.0 * len(wins) / len(results) if results else None
    factor = (sum(wins) / -sum(losses)) if losses else None
    return len(results), len(wins), len(losses), rate, factor


def weekly_messages(book: TradeBook) -> list[Message]:
    """One summary per complete week (Monday to Friday) on or after the forward start."""

    returns = book.daily_returns
    if returns.empty:
        return []
    through = pd.Timestamp(book.through_day, tz="UTC")
    start = pd.Timestamp(book.forward_start, tz="UTC")
    first_monday = start - pd.Timedelta(days=start.dayofweek)
    complete = ((through - first_monday).days - 4) // 7 + 1  # weeks whose Friday is sealed
    mondays = [first_monday + pd.Timedelta(days=7 * week) for week in range(max(complete, 0))]
    messages = []
    for monday in mondays:
        friday = monday + pd.Timedelta(days=4)
        week = returns.loc[monday:friday + pd.Timedelta(hours=23)]
        to_date = returns.loc[:friday + pd.Timedelta(hours=23)]
        equity = to_date.cumsum().to_numpy()
        peak = np.maximum.accumulate(np.r_[0.0, equity])[1:]
        drawdown = 100.0 * (1.0 - float(np.exp(-(peak - equity).max()))) if len(equity) else 0.0
        week_end = str(friday.date())
        closed_week = [trade for trade in book.closed() if str(monday.date()) <= trade.closed_on <= week_end]
        closed_all = [trade for trade in book.closed() if trade.closed_on <= week_end]
        total, wins, losses, rate, factor = _closed_stats(closed_all)
        week_total, week_wins, week_losses, _, _ = _closed_stats(closed_week)
        swap = book.swap_returns.loc[:friday + pd.Timedelta(hours=23)]
        coverage = 100.0 * float(swap.notna().mean()) if len(swap) else 0.0
        lines = [
            f"📊 Resumen semanal {_day(str(monday.date()))} a {_day(week_end)} · {PAPER}",
            f"Semana: {_pct(100.0 * float(np.expm1(week.sum())))} · "
            f"Acumulado: {_pct(100.0 * float(np.expm1(to_date.sum())))}",
            f"Cerradas esta semana: {week_total} (✅ {week_wins} · ❌ {week_losses})",
            f"Cerradas desde el inicio: {total} (✅ {wins} · ❌ {losses})"
            + (f" · acierto {_number(rate, 0)}%" if rate is not None else "")
            + (f" · factor de beneficio {_number(factor)}" if factor is not None else ""),
            f"Caída máxima: {_pct(drawdown, signed=False)}",
        ]
        if monday == mondays[-1]:
            positions = [f"{_side(trade)} {trade.symbol} {_pct(trade.pnl_percent)}" for trade in book.open()]
            lines.append(f"Abiertas ({len(positions)}): " + (" · ".join(positions) if positions else "ninguna"))
            lines.append(_rule_line(book.rule))
        lines.append(f"Swap real del bróker cubierto: {_number(coverage, 0)}% de los días")
        lines.append("Semana y acumulado: netos de costes estimados · operaciones: resultado bruto")
        lines.append(DISCLAIMER)
        iso = friday.isocalendar()
        messages.append(Message(f"forward:week:{iso[0]}-W{iso[1]:02d}", "week", week_end, 3, "\n".join(lines)))
    return messages


def start_message(book: TradeBook) -> Message:
    already = [trade for trade in book.trades if trade.opened_before_start]
    lines = [
        f"▶️ Seguimiento en {PAPER} iniciado · estrategia valor real 5 años · 9 pares contra USD",
        "Riesgo máximo 0,5% del capital por operación · stop loss y take profit siempre · "
        "rebalanceo cada 21 días hábiles",
        "Posiciones abiertas al inicio: " + (" · ".join(
            f"{_side(trade)} {trade.symbol} (desde {_day(trade.opened_on)})" for trade in already) or "ninguna"),
        DISCLAIMER,
    ]
    return Message("forward:start", "start", book.forward_start, 0, "\n".join(lines))


def rule_messages(book: TradeBook) -> list[Message]:
    messages = []
    for look in book.rule.get("looks", []):
        t_value = look.get("t")
        text = (f"🏁 Revisión anual {look['look']} ({_day(look['on'])}) · {PAPER}\n"
                f"t de Newey-West: {_number(t_value) if t_value is not None else '-'} "
                f"(hace falta {_number(look['boundary'])} para confirmar)\n"
                f"Swap real cubierto: {_number(100.0 * look['swap_coverage'], 0)}% de los días")
        if look.get("confirmation_withheld"):
            text += "\nConfirmación retenida: el swap real no cubre lo suficiente o su total no es positivo."
        text += f"\n{DISCLAIMER}"
        messages.append(Message(f"forward:look:{look['look']}", "look", look["on"], 4, text))
    status = book.rule.get("status", "ONGOING")
    if status != "ONGOING":
        text = (f"🏁 Estado final del seguimiento: {STATUS_TEXT.get(status, status)} ({_day(book.rule['on'])}) · "
                f"{PAPER}\nEl registro queda cerrado. Ningún resultado activa operaciones reales.\n{DISCLAIMER}")
        messages.append(Message(f"forward:final:{status}", "final", book.rule["on"], 5, text))
    return messages


DEMO = "⚙️ DEMO MT5"
DEMO_NOTE = "Cuenta demo: dinero virtual. Copia automática del libro en papel."


def demo_messages(run: Any, day: str) -> list[Message]:
    """One message per order the demo executor sent, and one per refusal or failure."""

    messages: list[Message] = []
    for item in run.opened:
        icon = "🟢" if item["side"] == "BUY" else "🔴"
        text = (f"{icon} {DEMO} · ABIERTA {'COMPRA' if item['side'] == 'BUY' else 'VENTA'} {item['symbol']}\n"
                f"Lote {item['lot']} · Entrada {item['price']}\n"
                f"Stop loss {item['sl']} · Take profit {item['tp']}\n"
                f"Riesgo {_number(item['risk_percent'])}% ({_number(item['risk_amount'])} de la cuenta)\n{DEMO_NOTE}")
        messages.append(Message(f"forward:demo:open:{item['trade_id']}:{item['ticket']}", "demo", day, 6, text))
    for item in run.closed:
        text = f"✖️ {DEMO} · CERRADA {item['trade_id']} (ticket {item['ticket']}) · por {item['by']}\n{DEMO_NOTE}"
        messages.append(Message(f"forward:demo:close:{item['trade_id']}:{item['ticket']}", "demo", day, 6, text))
    for item in run.modified:
        text = (f"↕️ {DEMO} · {item['trade_id']}: nuevo stop loss {item['sl']} · take profit {item['tp']}\n"
                f"{DEMO_NOTE}")
        messages.append(Message(f"forward:demo:sltp:{item['trade_id']}:{item['sl']}:{item['tp']}", "demo", day, 6,
                                text))
    problems = run.failed + [item for item in run.skipped if not str(item.get("reason", "")).startswith(
        ("LEVELS_INVALID", "SPREAD_TOO_WIDE"))]
    if not run.released:
        problems = [{"trade_id": "-", "reason": f"{run.code}: {run.detail}"}]
    for item in problems:
        text = (f"⚠️ {DEMO}: {item.get('trade_id', item.get('ticket', '-'))} no ejecutada\n"
                f"Motivo: {item.get('reason', '')}\n{DEMO_NOTE}")
        messages.append(Message(f"forward:demo:problem:{item.get('trade_id', item.get('ticket'))}:"
                                f"{str(item.get('reason', ''))[:40]}:{day}", "demo", day, 7, text))
    for item in run.skipped:
        if str(item.get("reason", "")).startswith(("LEVELS_INVALID", "SPREAD_TOO_WIDE")):
            text = (f"⏸️ {DEMO}: {item['trade_id']} en espera\nMotivo: {item['reason']}\n"
                    f"Se reintenta en la próxima rutina.\n{DEMO_NOTE}")
            messages.append(Message(f"forward:demo:wait:{item['trade_id']}:{day}", "demo", day, 7, text))
    return messages


def daily_status_message(book: TradeBook, day: str, demo: Any | None, demo_enabled: bool) -> Message:
    """One status message per day, so a quiet book still shows the bot is alive and what it holds."""

    held = book.open()
    lines = [f"📋 Estado diario {_day(day)} · datos hasta {_day(book.through_day)}",
             f"{PAPER.capitalize()}: {len(held)} posiciones abiertas" + (": " if held else "")
             + " · ".join(f"{_side(trade)} {trade.symbol} {_number(trade.pips, 0)} pips" for trade in held)]
    state = ("off" if not demo_enabled else "none" if demo is None
             else f"blocked-{demo.code}" if not demo.released else f"on-{len(demo.holding)}")
    if not demo_enabled:
        lines.append(f"{DEMO}: DESACTIVADA. No se abren operaciones en la cuenta demo. "
                     "Para activarla ejecuta scripts\\enable_demo_trading.ps1 en el servidor.")
    elif demo is None:
        lines.append(f"{DEMO}: no se ejecutó en esta rutina (mira las alertas).")
    elif not demo.released:
        lines.append(f"{DEMO}: BLOQUEADA · {demo.code}: {demo.detail}")
    else:
        lines.append(f"{DEMO}: activa · {len(demo.holding)} posiciones del bot abiertas · hoy abrió "
                     f"{len(demo.opened)} y cerró {len(demo.closed)}")
    lines.append("Las posiciones cambian en los rebalanceos (cada 21 días hábiles) o al tocar stop loss / take profit.")
    lines.append(DISCLAIMER)
    # A second run the same day sends a new status only when the demo state changed (say, just enabled).
    return Message(f"forward:daily:{day}:{state}", "daily", day, 8, "\n".join(lines))


def alert_message(code: str, detail: str = "", on: str | None = None) -> Message:
    day = on or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    action = ALERT_ACTIONS.get(code, "Revisa la salida de la rutina.")
    text = (f"⚠️ Seguimiento en {PAPER}: {code}\n{action}" + (f"\nDetalle: {detail[:500]}" if detail else "")
            + f"\n{DISCLAIMER}")
    return Message(f"forward:alert:{code}:{day}", "alert", day, 9, text)


def check_message(on: str) -> Message:
    text = (f"✅ Prueba de Telegram del seguimiento en {PAPER}: el bot puede escribir en este chat.\n"
            f"Los mensajes llegan después de cada rutina semanal.\n{DISCLAIMER}")
    return Message(f"forward:test:{on}", "test", on, 0, text)


def build_messages(book: TradeBook) -> list[Message]:
    """Every message the record supports, in date order (a rerun skips those already sent)."""

    if book.daily_returns.empty:
        return []
    messages = [start_message(book)]
    messages += [open_message(trade) for trade in book.trades if not trade.opened_before_start]
    messages += [close_message(trade, book.forward_start) for trade in book.closed()]
    messages += weekly_messages(book)
    messages += rule_messages(book)
    return sorted(messages, key=lambda item: (item.on, item.order, item.key))


def deliver(messages: Sequence[Message], notifier: Any, preview: Path | None = None,
            pause_seconds: float = 3.0, sleep: Callable[[float], None] = time.sleep) -> dict[str, int]:
    """Send each message once, in order, and rewrite the local preview with every message.

    The first failure stops the run: the rest wait for the next run, so the
    channel never shows a close before its open or an old summary after a new
    one. Sends are spaced out because Telegram groups and channels accept
    about 20 messages a minute.
    """

    counts = {"sent": 0, "skipped": 0, "disabled": 0, "failed": 0, "deferred": 0}
    statuses: dict[str, str] = {}
    for position, message in enumerate(messages):
        result = notifier.send_text(idempotency_key=message.key, text=message.text,
                                    payload={"kind": message.kind, "on": message.on})
        status = result.status if result.status in {"SENT", "SKIPPED", "DISABLED"} else "FAILED"
        statuses[message.key] = status
        counts[status.lower()] += 1
        if status == "FAILED":
            counts["deferred"] = len(messages) - position - 1
            break
        if status == "SENT" and pause_seconds > 0:
            sleep(pause_seconds)
    if preview is not None:
        preview.parent.mkdir(parents=True, exist_ok=True)
        text = "".join(f"[{message.on}] {message.key} ({statuses.get(message.key, 'DEFERRED')})\n{message.text}\n\n"
                       for message in messages)
        preview.write_text(text, encoding="utf-8", newline="\n")
    return counts
