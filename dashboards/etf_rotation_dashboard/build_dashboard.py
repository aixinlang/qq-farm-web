from __future__ import annotations

import csv
import importlib.util
import json
import math
from datetime import datetime
from pathlib import Path
from typing import Any


def find_project_root(start: Path) -> Path:
    for path in [start, *start.parents]:
        if (path / "results").exists() and (path / "cache").exists():
            return path
    return start.parents[1]


ROOT = find_project_root(Path(__file__).resolve().parent)
RESULTS = ROOT / "results"
QFQ = ROOT / "cache" / "qfq"
OUT = Path(__file__).resolve().parent


FALLBACK_NAMES = {
    "510330": "沪深300ETF",
    "510500": "中证500ETF",
    "159845": "中证1000ETF",
    "588000": "科创50ETF",
    "159915": "创业板ETF",
    "159949": "创业板50ETF",
    "588080": "科创芯片ETF",
    "159562": "黄金股ETF",
    "159309": "油气ETF",
    "512660": "军工ETF",
    "159992": "创新药ETF",
    "159825": "农业ETF",
    "515790": "光伏ETF",
    "516160": "新能源车ETF",
    "159755": "电池ETF",
    "516020": "化工ETF",
    "515220": "煤炭ETF",
    "512800": "银行ETF",
    "515880": "通信ETF",
    "512400": "有色ETF",
    "515210": "钢铁ETF",
    "512480": "半导体ETF",
    "159869": "游戏ETF",
    "512000": "券商ETF",
    "159934": "黄金ETF",
    "510880": "红利ETF",
    "513650": "标普500ETF",
    "513300": "纳斯达克ETF",
    "513100": "纳指100ETF",
    "159511": "恒生科技ETF",
    "513060": "恒生医疗ETF",
    "164824": "印度基金LOF",
    "513030": "德国ETF",
    "513080": "法国ETF",
    "513880": "日经225ETF",
    "513310": "中韩半导体ETF",
    "520830": "沙特ETF",
    "518880": "黄金ETF",
    "159980": "有色金属ETF",
    "161129": "原油LOF",
    "159981": "能源化工ETF",
    "159985": "豆粕ETF",
    "511260": "十年国债ETF",
    "511880": "银华日利ETF",
    "159227": "航空航天ETF",
}


def read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    for encoding in ("utf-8-sig", "utf-8"):
        try:
            return json.loads(path.read_text(encoding=encoding))
        except UnicodeDecodeError:
            continue
    return default


def read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def num(value: Any, default: float = 0.0) -> float:
    try:
        if value in ("", None):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def pct(value: float, digits: int = 2, sign: bool = False) -> str:
    prefix = "+" if sign and value > 0 else ""
    return f"{prefix}{value:.{digits}f}%"


def load_strategy_meta() -> tuple[dict[str, str], dict[str, str], list[str]]:
    names = dict(FALLBACK_NAMES)
    categories: dict[str, str] = {}
    symbols: list[str] = []
    step2_path = ROOT / "step2_backtest.py"
    if not step2_path.exists():
        return names, categories, symbols
    try:
        spec = importlib.util.spec_from_file_location("step2_backtest_for_etf_dashboard", step2_path)
        if spec and spec.loader:
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            params = getattr(module, "P", object())
            names.update({str(k): str(v) for k, v in getattr(params, "ETF_NAMES", {}).items()})
            categories.update({str(k): str(v) for k, v in getattr(params, "ETF_CATEGORY", {}).items()})
            symbols = [str(x) for x in getattr(params, "ATTACK_POOL", [])]
    except Exception:
        pass
    return names, categories, symbols


def price_rows(symbol: str) -> list[dict[str, str]]:
    return read_csv(QFQ / f"{symbol}.csv")


def close_back(rows: list[dict[str, str]], back: int) -> float | None:
    if len(rows) <= back:
        return None
    value = num(rows[-1 - back].get("close"), math.nan)
    return value if math.isfinite(value) and value > 0 else None


def return_days(rows: list[dict[str, str]], days: int) -> float | None:
    latest = close_back(rows, 0)
    prev = close_back(rows, days)
    if latest is None or prev is None:
        return None
    return (latest / prev - 1.0) * 100


def volatility_63(rows: list[dict[str, str]]) -> float | None:
    if len(rows) < 65:
        return None
    closes = [num(row.get("close"), math.nan) for row in rows[-64:]]
    returns = []
    for prev, curr in zip(closes, closes[1:]):
        if math.isfinite(prev) and math.isfinite(curr) and prev > 0:
            returns.append(curr / prev - 1.0)
    if len(returns) < 20:
        return None
    avg = sum(returns) / len(returns)
    variance = sum((item - avg) ** 2 for item in returns) / max(len(returns) - 1, 1)
    return math.sqrt(variance) * math.sqrt(252) * 100


def nav_series(portfolio: list[dict[str, str]], benchmark: list[dict[str, str]]) -> list[dict[str, Any]]:
    if not portfolio:
        return []
    base_value = num(portfolio[0].get("total_value"), 1.0) or 1.0
    benchmark_map = {row.get("date"): num(row.get("nav"), 1.0) for row in benchmark}
    points = []
    for row in portfolio:
        date = row.get("date", "")
        strategy = num(row.get("total_value")) / base_value
        base = benchmark_map.get(date, 1.0)
        points.append(
            {
                "date": date,
                "strategy": round(strategy, 6),
                "benchmark": round(base, 6),
                "drawdown": round(num(row.get("drawdown")), 4),
                "dailyReturn": round(num(row.get("daily_return")) * 100, 4),
            }
        )
    return points


def monthly_matrix(portfolio: list[dict[str, str]]) -> dict[str, Any]:
    monthly: dict[str, tuple[float, float]] = {}
    for row in portfolio:
        key = row.get("date", "")[:7]
        value = num(row.get("total_value"))
        if not key:
            continue
        if key not in monthly:
            monthly[key] = (value, value)
        else:
            monthly[key] = (monthly[key][0], value)
    matrix: dict[str, dict[str, float]] = {}
    annual: dict[str, float] = {}
    for key, (start, end) in sorted(monthly.items()):
        if start <= 0:
            continue
        year, month = key.split("-")
        value = (end / start - 1.0) * 100
        matrix.setdefault(year, {})[month] = round(value, 2)
    for year, months in matrix.items():
        total = 1.0
        for value in months.values():
            total *= 1 + value / 100
        annual[year] = round((total - 1) * 100, 2)
    return {"matrix": matrix, "annual": annual}


def latest_target(last_signal: dict[str, Any], names: dict[str, str], categories: dict[str, str]) -> list[dict[str, Any]]:
    weights = last_signal.get("target_weights") or {}
    rows = []
    for symbol, weight in weights.items():
        value = num(weight) * 100
        if value <= 0:
            continue
        rows.append(
            {
                "symbol": symbol,
                "name": names.get(symbol, symbol),
                "category": categories.get(symbol, "ETF"),
                "weight": round(value, 2),
            }
        )
    return sorted(rows, key=lambda item: item["weight"], reverse=True)


def latest_actual(weights_rows: list[dict[str, str]], names: dict[str, str], categories: dict[str, str]) -> dict[str, Any]:
    if not weights_rows:
        return {"date": "", "cash": 0, "items": []}
    row = weights_rows[-1]
    items = []
    for symbol, value in row.items():
        if symbol in {"date", "cash_pct"}:
            continue
        weight = num(value)
        if abs(weight) >= 0.01:
            items.append(
                {
                    "symbol": symbol,
                    "name": names.get(symbol, symbol),
                    "category": categories.get(symbol, "ETF"),
                    "weight": round(weight, 2),
                }
            )
    return {
        "date": row.get("date", ""),
        "cash": round(num(row.get("cash_pct")), 2),
        "items": sorted(items, key=lambda item: item["weight"], reverse=True),
    }


def candidate_rows(symbols: list[str], target_symbols: set[str], names: dict[str, str], categories: dict[str, str]) -> list[dict[str, Any]]:
    rows = []
    for symbol in sorted(set(symbols) | target_symbols):
        prices = price_rows(symbol)
        ret20 = return_days(prices, 20)
        ret60 = return_days(prices, 60)
        ret125 = return_days(prices, 125)
        vol = volatility_63(prices)
        score = (ret20 or 0) * 0.25 + (ret60 or 0) * 0.35 + (ret125 or 0) * 0.40
        latest_price = close_back(prices, 0)
        rows.append(
            {
                "symbol": symbol,
                "name": names.get(symbol, symbol),
                "category": categories.get(symbol, "ETF"),
                "price": round(latest_price or 0, 4),
                "ret20": round(ret20 or 0, 2),
                "ret60": round(ret60 or 0, 2),
                "ret125": round(ret125 or 0, 2),
                "vol63": round(vol or 0, 2),
                "score": round(score, 2),
                "held": symbol in target_symbols,
                "latestDate": prices[-1].get("date") if prices else "",
            }
        )
    rows.sort(key=lambda item: item["score"], reverse=True)
    for index, row in enumerate(rows, start=1):
        row["rank"] = index
    return rows


def holding_role(category: str, symbol: str) -> str:
    if category in {"债券", "货币"} or symbol.startswith("511"):
        return "防守稳定器"
    if category in {"成长科技", "半导体", "通信"}:
        return "进攻成长仓"
    if category in {"红利", "银行"}:
        return "低波收益仓"
    if category in {"黄金", "有色", "能源", "能化商品", "煤炭"}:
        return "周期/商品仓"
    if category in {"美股", "港股", "日本", "德国", "法国"}:
        return "海外分散仓"
    return "轮动配置仓"


def explain_holding(
    holding: dict[str, Any],
    candidate: dict[str, Any] | None,
    signal_state_payload: dict[str, Any],
    top_score_map: dict[str, Any],
) -> dict[str, Any]:
    symbol = holding["symbol"]
    category = holding.get("category", "ETF")
    weight = num(holding.get("weight"))
    rank = candidate.get("rank") if candidate else None
    ret20 = num(candidate.get("ret20")) if candidate else 0.0
    ret60 = num(candidate.get("ret60")) if candidate else 0.0
    ret125 = num(candidate.get("ret125")) if candidate else 0.0
    vol63 = num(candidate.get("vol63")) if candidate else 0.0
    score = num(candidate.get("score")) if candidate else 0.0
    role = holding_role(category, symbol)

    reasons: list[str] = []
    if role == "防守稳定器":
        reasons.append("组合当前处于偏防守/震荡环境时，债券仓用于降低权益波动，并给组合留出稳定底仓。")
    elif role == "进攻成长仓":
        reasons.append("该标的属于成长科技方向，当前进入目标持仓，说明策略仍保留部分进攻预算。")
    elif role == "周期/商品仓":
        reasons.append("该标的承担周期或商品方向的补充暴露，用于在权益主线之外分散收益来源。")
    elif role == "低波收益仓":
        reasons.append("该标的偏低波或红利收益属性，通常用于降低组合进攻仓的波动。")
    else:
        reasons.append("该标的由轮动模型纳入目标组合，用于补充当前市场环境下的收益来源。")

    if rank:
        if rank <= 10:
            reasons.append(f"候选池观察排名第 {rank}，在当前基金池里处于靠前位置。")
        elif weight >= 20:
            reasons.append(f"候选池观察排名第 {rank}，但仓位较高，说明它更多来自组合层面的防守/分散约束，而不是单纯短期排名。")
        else:
            reasons.append(f"候选池观察排名第 {rank}，属于组合中的辅助配置。")

    if ret20 > 8 and ret60 > 20:
        reasons.append(f"短中期动量较强：20日 {ret20:.2f}%，60日 {ret60:.2f}%。")
    elif ret60 > 10 or ret125 > 20:
        reasons.append(f"中长期趋势仍有支撑：60日 {ret60:.2f}%，125日 {ret125:.2f}%。")
    elif role == "防守稳定器":
        reasons.append("债券类标的不追求高动量排名，主要看稳定性和与权益资产的低相关。")
    else:
        reasons.append("短期动量不是最强，仓位更多来自组合分散或类别约束。")

    if weight >= 25:
        reasons.append(f"权重达到 {weight:.0f}%，属于核心仓位，需要重点复核它是否符合当前市场状态。")
    elif weight >= 15:
        reasons.append(f"权重 {weight:.0f}%，属于主要配置仓。")
    else:
        reasons.append(f"权重 {weight:.0f}%，属于卫星或补充仓位。")

    if vol63 > 45 and role != "防守稳定器":
        risk = f"63日年化波动约 {vol63:.2f}%，波动偏高，适合配合仓位上限和调仓容忍度观察。"
    elif role == "防守稳定器":
        risk = f"63日年化波动约 {vol63:.2f}%，主要作用是平滑组合。"
    else:
        risk = f"63日年化波动约 {vol63:.2f}%，风险处于可观察区间。"

    top_score = top_score_map.get(symbol)
    if top_score:
        score_note = f"飞书信号Top分数/权重口径：{top_score[2]}。"
    else:
        score_note = "未进入飞书Top分数列表，仍可能因组合约束、类别预算或防守需求进入目标持仓。"

    return {
        **holding,
        "rank": rank,
        "score": round(score, 2),
        "role": role,
        "ret20": round(ret20, 2),
        "ret60": round(ret60, 2),
        "ret125": round(ret125, 2),
        "vol63": round(vol63, 2),
        "marketContext": {
            "avgScore": signal_state_payload.get("avgScore"),
            "breadth": signal_state_payload.get("breadth"),
            "attackBudget": signal_state_payload.get("attackBudget"),
            "isBull": signal_state_payload.get("isBull"),
            "isChoppy": signal_state_payload.get("isChoppy"),
        },
        "scoreNote": score_note,
        "riskNote": risk,
        "reasons": reasons,
    }


def holding_explanations(
    target: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    signal_state_payload: dict[str, Any],
    latest_history: dict[str, Any],
) -> list[dict[str, Any]]:
    candidate_map = {item["symbol"]: item for item in candidates}
    top_score_map = {str(item[0]): item for item in (latest_history.get("top_scores") or []) if item}
    return [
        explain_holding(item, candidate_map.get(item["symbol"]), signal_state_payload, top_score_map)
        for item in target
    ]


def rebalance_history(target_rows: list[dict[str, str]], names: dict[str, str]) -> list[dict[str, Any]]:
    history = []
    previous: tuple[tuple[str, float], ...] | None = None
    for row in target_rows:
        weights = {
            symbol: round(num(value) * 100, 2)
            for symbol, value in row.items()
            if symbol != "date" and abs(num(value) * 100) >= 0.01
        }
        signature = tuple(sorted(weights.items()))
        if signature == previous:
            continue
        previous = signature
        history.append(
            {
                "date": row.get("date", ""),
                "holdings": [
                    {"symbol": symbol, "name": names.get(symbol, symbol), "weight": weight}
                    for symbol, weight in sorted(weights.items(), key=lambda item: item[1], reverse=True)
                ],
                "gross": round(sum(weights.values()), 2),
                "count": len(weights),
            }
        )
    return history


def data_health(summary: dict[str, Any], names: dict[str, str]) -> dict[str, Any]:
    source_by_code = summary.get("download_source_by_code") or {}
    fallback_codes = [
        {"symbol": symbol, "name": names.get(symbol, symbol), "source": source}
        for symbol, source in source_by_code.items()
        if "新浪" in str(source)
    ]
    quality_codes = summary.get("quality_issue_codes") or []
    return {
        "runTime": summary.get("run_time", ""),
        "poolSize": summary.get("pool_size", 0),
        "successCount": summary.get("success_count", 0),
        "cachedCount": summary.get("cached_count", 0),
        "failedCount": summary.get("failed_count", 0),
        "freshCoveragePct": summary.get("fresh_coverage_pct", 0),
        "referenceLatestDate": summary.get("reference_latest_date", ""),
        "expectedLatestDate": summary.get("expected_latest_date", ""),
        "sourceCounts": summary.get("download_source_counts") or {},
        "fallbackCodes": fallback_codes,
        "qualityIssueCodes": [{"symbol": code, "name": names.get(code, code)} for code in quality_codes],
        "staleCodes": summary.get("stale_codes") or [],
        "failedCodes": summary.get("failed_codes") or [],
    }


def recent_trades(trades: list[dict[str, str]], limit: int = 16) -> list[dict[str, Any]]:
    rows = []
    for row in trades[-limit:]:
        rows.append(
            {
                "date": row.get("date", ""),
                "signalDate": row.get("signal_date", ""),
                "symbol": row.get("symbol", ""),
                "name": row.get("name", row.get("symbol", "")),
                "direction": row.get("direction", ""),
                "price": round(num(row.get("exec_price")), 4),
                "amount": round(num(row.get("amount")), 2),
                "commission": round(num(row.get("commission")), 2),
            }
        )
    return list(reversed(rows))


def signal_state(signal_meta: list[dict[str, str]]) -> dict[str, Any]:
    if not signal_meta:
        return {}
    row = signal_meta[-1]
    return {
        "date": row.get("date", ""),
        "isBull": str(row.get("_is_bull", "")).lower() == "true",
        "isChoppy": str(row.get("_is_choppy", "0")) in {"1", "true", "True"},
        "avgScore": round(num(row.get("_avg_score")), 4),
        "breadth": round(num(row.get("_breadth")) * 100, 2),
        "attackBudget": round(num(row.get("_attack_budget")) * 100, 2),
        "rebalanceSignal": int(num(row.get("_rebalance_signal"))),
        "rebalanceTurnover": round(num(row.get("_rebalance_turnover")) * 100, 2),
        "practicalSkipped": int(num(row.get("_practical_skipped"))),
    }


def xueqiu_plan(plan: dict[str, Any], names: dict[str, str]) -> dict[str, Any]:
    changes = []
    for item in ((plan.get("diff_summary") or {}).get("changes") or []):
        symbol = str(item.get("symbol", ""))
        changes.append(
            {
                "symbol": symbol,
                "name": names.get(symbol, symbol),
                "current": round(num(item.get("current_weight")), 2),
                "target": round(num(item.get("target_weight")), 2),
                "delta": round(num(item.get("delta")), 2),
                "action": item.get("action", ""),
            }
        )
    return {
        "portfolioCode": plan.get("portfolio_code", ""),
        "signalDate": plan.get("signal_date", ""),
        "execDate": plan.get("exec_date", ""),
        "changeCount": (plan.get("diff_summary") or {}).get("change_count", 0),
        "buyCount": (plan.get("diff_summary") or {}).get("buy_count", 0),
        "sellCount": (plan.get("diff_summary") or {}).get("sell_count", 0),
        "changes": sorted(changes, key=lambda item: abs(item["delta"]), reverse=True),
    }


def latest_signal_history() -> dict[str, Any]:
    path = RESULTS / "signal_history.jsonl"
    if not path.exists():
        return {}
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not lines:
        return {}
    try:
        return json.loads(lines[-1])
    except json.JSONDecodeError:
        return {}


def main() -> None:
    names, categories, symbols = load_strategy_meta()
    metrics = read_json(RESULTS / "metrics.json", {})
    last_signal = read_json(RESULTS / "last_signal.json", {})
    download_summary = read_json(RESULTS / "step1_download_summary.json", {})
    latest_plan = read_json(RESULTS / "xueqiu_rebalance_plan_latest.json", {})
    latest_history = latest_signal_history()
    portfolio = read_csv(RESULTS / "portfolio.csv")
    benchmark = read_csv(RESULTS / "benchmark_nav.csv")
    weights = read_csv(RESULTS / "weights.csv")
    target_weights = read_csv(RESULTS / "target_weights.csv")
    trades = read_csv(RESULTS / "trades.csv")
    meta = read_csv(RESULTS / "signal_meta.csv")

    target = latest_target(last_signal, names, categories)
    target_symbols = {item["symbol"] for item in target}
    if not symbols and weights:
        symbols = [key for key in weights[0].keys() if key not in {"date", "cash_pct"}]

    signal_state_payload = signal_state(meta)
    candidates = candidate_rows(symbols, target_symbols, names, categories)

    payload = {
        "project": {
            "name": "ETF基金轮动回测看板",
            "tagline": "以双动量信号驱动的场内基金组合监控",
            "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        },
        "metrics": {
            "totalReturn": metrics.get("total_return", 0),
            "annualReturn": metrics.get("annual_return", 0),
            "maxDrawdown": metrics.get("max_drawdown", 0),
            "sharpe": metrics.get("sharpe_ratio", 0),
            "sortino": metrics.get("sortino_ratio", 0),
            "calmar": metrics.get("calmar_ratio", 0),
            "winRate": metrics.get("win_rate", 0),
            "profitLossRatio": metrics.get("profit_loss_ratio", 0),
            "annualVolatility": metrics.get("annual_volatility", 0),
            "latestDailyReturn": metrics.get("latest_daily_return", 0),
            "finalValue": metrics.get("final_value", 0),
            "initialCapital": metrics.get("initial_capital", 0),
            "benchmarkAnnual": metrics.get("benchmark_annual", 0),
            "totalCommission": metrics.get("total_commission", 0),
            "totalTrades": metrics.get("total_trades", 0),
            "rebalanceDays": metrics.get("rebalance_days", 0),
            "avgWeeklyRebalances": metrics.get("avg_weekly_rebalances", 0),
            "maxWeeklyRebalances": metrics.get("max_weekly_rebalances", 0),
            "maxDdDuration": metrics.get("max_dd_duration", 0),
            "start": metrics.get("backtest_start", ""),
            "end": metrics.get("backtest_end", ""),
        },
        "series": nav_series(portfolio, benchmark),
        "monthly": monthly_matrix(portfolio),
        "targetHoldings": target,
        "holdingExplanations": holding_explanations(target, candidates, signal_state_payload, latest_history),
        "actualHoldings": latest_actual(weights, names, categories),
        "candidates": candidates,
        "history": rebalance_history(target_weights, names),
        "dataHealth": data_health(download_summary, names),
        "recentTrades": recent_trades(trades),
        "signal": {
            "signalDate": last_signal.get("signal_date", ""),
            "execDate": last_signal.get("exec_date", ""),
            "changes": last_signal.get("changes") or [],
            "state": signal_state_payload,
            "topScores": latest_history.get("top_scores") or [],
            "marketStatus": latest_history.get("market_status", ""),
        },
        "xueqiu": xueqiu_plan(latest_plan, names),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    (OUT / "data.js").write_text(f"window.ETF_ROTATION_DASHBOARD_DATA = {data};\n", encoding="utf-8")
    print(f"Wrote {(OUT / 'data.js').resolve()}")


if __name__ == "__main__":
    main()
