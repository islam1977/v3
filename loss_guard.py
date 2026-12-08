"""Historical loss-avoidance gate for the Binance Spot scanner.

Uses only completed outcomes already recorded in early_pump_signal_results.csv.
No future candles or current-signal outcome fields are used. Small cohorts are
smoothed toward the global loss rate and never trigger a hard block.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
from collections import defaultdict
from typing import Any

DEFAULT_TRACK_FILE = "early_pump_signal_results.csv"
MIN_GROUP_N = 8
MIN_SYMBOL_N = 4
PRIOR_STRENGTH = 5.0
BLOCK_RISK = 78.0


def _num(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
        return number if math.isfinite(number) else default
    except (TypeError, ValueError):
        return default


def _outcome(row: dict[str, str]) -> bool | None:
    """True means loss; False means win; None means outcome is not usable."""
    outcome = (row.get("outcome") or "").strip().upper()
    status = (row.get("status") or "").strip().upper()
    if outcome == "SL":
        return True
    if outcome == "TP1":
        return False
    if outcome == "TIMEOUT":
        exit_pct = row.get("exit_pct")
        if exit_pct in (None, ""):
            return None
        return _num(exit_pct) <= 0
    # Older rows may only contain a completed 4h/24h return. Use the 4h
    # return only when the record is completed and explicit outcome is absent.
    if status == "COMPLETED" and row.get("result_4h") not in (None, ""):
        return _num(row.get("result_4h")) < 0
    return None


def _score_band(score: float) -> str:
    if score < 75:
        return "lt75"
    if score < 85:
        return "75_84"
    return "ge85"


def load_history(path: str = DEFAULT_TRACK_FILE) -> list[dict[str, Any]]:
    if not os.path.exists(path):
        return []
    rows: list[dict[str, Any]] = []
    with open(path, newline="", encoding="utf-8-sig") as handle:
        for raw in csv.DictReader(handle):
            loss = _outcome(raw)
            if loss is None:
                continue
            rows.append({
                "symbol": (raw.get("symbol") or "").strip().upper(),
                "setup": (raw.get("setup") or "").strip().upper(),
                "lane": (raw.get("lane") or "").strip().upper() or "UNKNOWN",
                "liquidity": (raw.get("liquidity") or "").strip().upper() or "UNKNOWN",
                "score_band": _score_band(_num(raw.get("score"))),
                "loss": bool(loss),
            })
    return rows


def _rate(rows: list[dict[str, Any]], key: str, value: str,
          prior_rate: float, min_n: int) -> tuple[float, int, int] | None:
    selected = [row for row in rows if row.get(key) == value]
    n = len(selected)
    if n < min_n:
        return None
    losses = sum(1 for row in selected if row["loss"])
    # Beta-style smoothing prevents tiny samples from appearing certain.
    rate = (losses + PRIOR_STRENGTH * prior_rate) / (n + PRIOR_STRENGTH)
    return rate, n, losses


def evaluate_loss_risk(signal: dict[str, Any],
                       history_path: str = DEFAULT_TRACK_FILE) -> dict[str, Any]:
    rows = load_history(history_path)
    if not rows:
        return {"risk": 0.0, "block": False, "reasons": [],
                "history_n": 0, "message": "NO_COMPLETED_HISTORY"}

    global_rate = sum(1 for row in rows if row["loss"]) / len(rows)
    symbol = str(signal.get("symbol") or "").upper()
    lane = str(signal.get("lane") or "UNKNOWN").upper()
    setup = str(signal.get("setup") or "").upper()
    liquidity = str(signal.get("liquidity") or "UNKNOWN").upper()
    band = _score_band(_num(signal.get("score")))

    cohorts = [
        ("symbol", "symbol", symbol, MIN_SYMBOL_N),
        ("lane_liquidity", "lane_liquidity", lane + "|" + liquidity, MIN_GROUP_N),
        ("setup_liquidity", "setup_liquidity", setup + "|" + liquidity, MIN_GROUP_N),
        ("lane_score", "lane_score", lane + "|" + band, MIN_GROUP_N),
    ]
    # Construct cohort labels for historical rows without mutating source data.
    enriched = []
    for row in rows:
        item = dict(row)
        item["lane_liquidity"] = item["lane"] + "|" + item["liquidity"]
        item["setup_liquidity"] = item["setup"] + "|" + item["liquidity"]
        item["lane_score"] = item["lane"] + "|" + item["score_band"]
        enriched.append(item)

    estimates = []
    reasons = []
    for label, key, value, minimum in cohorts:
        if not value or value.startswith("|"):
            continue
        result = _rate(enriched, key, value, global_rate, minimum)
        if result is None:
            continue
        rate, n, losses = result
        estimates.append(rate)
        reasons.append({
            "cohort": label, "observations": n, "losses": losses,
            "loss_rate_pct": round(rate * 100, 1),
        })

    if not estimates:
        return {"risk": round(global_rate * 100, 1), "block": False,
                "reasons": [], "history_n": len(rows),
                "message": "INSUFFICIENT_RELEVANT_COHORT_DATA"}

    # Conservative blend: global prior + strongest relevant cohort, not a
    # machine-learning probability claim.
    risk = 0.35 * global_rate + 0.65 * max(estimates)
    strong_bad_cohort = any(
        item["observations"] >= (MIN_SYMBOL_N if item["cohort"] == "symbol" else MIN_GROUP_N)
        and item["loss_rate_pct"] >= BLOCK_RISK
        for item in reasons
    )
    return {
        "risk": round(risk * 100, 1),
        "block": bool(strong_bad_cohort and risk * 100 >= BLOCK_RISK),
        "reasons": reasons,
        "history_n": len(rows),
        "message": "HISTORICAL_COHORT_RISK",
    }


def build_report(path: str = DEFAULT_TRACK_FILE) -> dict[str, Any]:
    rows = load_history(path)
    total = len(rows)
    losses = sum(1 for row in rows if row["loss"])
    return {
        "file": path,
        "completed_outcomes": total,
        "losses": losses,
        "wins": total - losses,
        "loss_rate_pct": round(100 * losses / total, 1) if total else None,
        "minimum_group_n": MIN_GROUP_N,
        "minimum_symbol_n": MIN_SYMBOL_N,
        "hard_block_risk_pct": BLOCK_RISK,
        "note": "Descriptive historical filter, not a guarantee or a trained predictive model.",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Historical loss-avoidance diagnostics")
    parser.add_argument("--report", action="store_true")
    parser.add_argument("--history", default=DEFAULT_TRACK_FILE)
    args = parser.parse_args()
    print(json.dumps(build_report(args.history), ensure_ascii=False, indent=2))
