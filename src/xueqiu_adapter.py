from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


XQ_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    ),
    "Host": "xueqiu.com",
    "Pragma": "no-cache",
    "Connection": "keep-alive",
    "Accept": "*/*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Cache-Control": "no-cache",
    "X-Requested-With": "XMLHttpRequest",
}

SEARCH_STOCK_URL = "https://xueqiu.com/stock/p/search.json"
REBALANCE_URL = "https://xueqiu.com/cubes/rebalancing/create.json"
CURRENT_URL = "https://xueqiu.com/cubes/rebalancing/current.json"
QUOTE_URL = "https://xueqiu.com/cubes/quote.json"


@dataclass
class XueQiuConfig:
    portfolio_code: str
    portfolio_market: str = "cn"
    comment_template: str = "double_momentum_codex2 rebalance {signal_date} -> {exec_date}"
    weight_threshold: float = 0.1
    weight_step_pct: float = 1.0
    rebalance_tolerance_pct: float = 2.0
    timeout: int = 20
    cookie_string: str = ""


def normalize_symbol(symbol: str) -> str:
    text = str(symbol).strip().upper()
    if text.startswith(("SH", "SZ")) and len(text) > 2:
        return text[2:]
    return text


def safe_float(value: Any, default: float | None = None) -> float | None:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def round_weights_to_step_pct(
    weights: dict[str, float],
    step_pct: float = 1.0,
    min_weight_threshold: float = 0.1,
) -> dict[str, float]:
    cleaned: dict[str, float] = {}
    for sym, weight in weights.items():
        pct = max(float(weight), 0.0)
        if pct <= 0:
            continue
        stepped = round(pct / step_pct) * step_pct
        if stepped >= min_weight_threshold:
            cleaned[str(sym)] = round(stepped, 2)
    return cleaned


def reconcile_weights_pct(
    weights: dict[str, float],
    max_total: float = 100.0,
    step_pct: float = 1.0,
    min_weight_threshold: float = 0.1,
) -> tuple[dict[str, float], float]:
    """Quantize holdings to the configured step and keep holdings + cash within max_total exactly."""
    cleaned = {
        str(sym): max(float(weight), 0.0)
        for sym, weight in weights.items()
        if float(weight) > 0
    }
    if not cleaned:
        return {}, round(max_total, 2)

    total_units = int(round(max_total / step_pct))
    rows = []
    assigned_units = 0
    for sym, weight in cleaned.items():
        raw_units = weight / step_pct
        floor_units = int(raw_units)
        assigned_units += floor_units
        rows.append(
            {
                "symbol": sym,
                "units": floor_units,
                "remainder": raw_units - floor_units,
                "weight": weight,
            }
        )

    remaining_units = total_units - assigned_units
    if remaining_units > 0:
        rows.sort(key=lambda item: (-item["remainder"], -item["weight"], item["symbol"]))
        for idx in range(remaining_units):
            rows[idx % len(rows)]["units"] += 1
    elif remaining_units < 0:
        rows.sort(key=lambda item: (item["remainder"], item["weight"], item["symbol"]))
        overflow = -remaining_units
        for item in rows:
            if overflow <= 0:
                break
            reducible = min(item["units"], overflow)
            item["units"] -= reducible
            overflow -= reducible

    cleaned = {}
    for item in rows:
        pct = round(item["units"] * step_pct, 2)
        if pct >= min_weight_threshold:
            cleaned[item["symbol"]] = pct

    total = round(sum(cleaned.values()), 2)
    cash = round(max(max_total - total, 0.0), 2)
    return cleaned, cash


def _parse_cookie_string(cookie_text: str) -> dict[str, str]:
    cookies: dict[str, str] = {}
    for item in cookie_text.split(";"):
        item = item.strip()
        if not item or "=" not in item:
            continue
        key, value = item.split("=", 1)
        cookies[key.strip()] = value.strip()
    return cookies


def ensure_local_files(config_dir: Path) -> dict[str, str]:
    config_dir.mkdir(parents=True, exist_ok=True)
    config_path = config_dir / "xueqiu_config.json"
    cookie_path = config_dir / "xueqiu_cookie.txt"
    template_path = config_dir / "xueqiu_config.template.json"
    cookie_template_path = config_dir / "xueqiu_cookie.template.txt"

    template = {
        "portfolio_code": "ZH000000",
        "portfolio_market": "cn",
        "comment_template": "double_momentum_codex2 rebalance {signal_date} -> {exec_date}",
        "weight_threshold": 0.1,
        "weight_step_pct": 1.0,
        "rebalance_tolerance_pct": 2.0,
        "timeout": 20,
    }
    if not template_path.exists():
        template_path.write_text(json.dumps(template, ensure_ascii=False, indent=2), encoding="utf-8")
    if not cookie_template_path.exists():
        cookie_template_path.write_text(
            "Paste the full Xueqiu web cookie here without quotes.\n",
            encoding="utf-8",
        )
    if not config_path.exists():
        config_path.write_text(json.dumps(template, ensure_ascii=False, indent=2), encoding="utf-8")
    if not cookie_path.exists():
        cookie_path.write_text("", encoding="utf-8")

    return {
        "config_path": str(config_path),
        "cookie_path": str(cookie_path),
        "template_path": str(template_path),
        "cookie_template_path": str(cookie_template_path),
    }


def load_config(config_dir: Path) -> XueQiuConfig:
    paths = ensure_local_files(config_dir)
    config_path = Path(paths["config_path"])
    cookie_path = Path(paths["cookie_path"])

    data = json.loads(config_path.read_text(encoding="utf-8"))
    cookie_string = cookie_path.read_text(encoding="utf-8").strip()
    if not cookie_string:
        raise FileNotFoundError(f"Xueqiu cookie is missing: {cookie_path}")

    portfolio_code = str(data.get("portfolio_code", "")).strip()
    if not portfolio_code:
        raise ValueError(f"xueqiu_config.json is missing portfolio_code: {config_path}")

    return XueQiuConfig(
        portfolio_code=portfolio_code,
        portfolio_market=str(data.get("portfolio_market", "cn")).strip() or "cn",
        comment_template=str(
            data.get("comment_template", "double_momentum_codex2 rebalance {signal_date} -> {exec_date}")
        ),
        weight_threshold=float(data.get("weight_threshold", 0.1)),
        weight_step_pct=float(data.get("weight_step_pct", 1.0)),
        rebalance_tolerance_pct=float(data.get("rebalance_tolerance_pct", 2.0)),
        timeout=int(data.get("timeout", 20)),
        cookie_string=cookie_string,
    )


def create_session(config: XueQiuConfig) -> requests.Session:
    session = requests.Session()
    retry = Retry(
        total=3,
        connect=3,
        read=3,
        backoff_factor=1.0,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET", "POST", "HEAD"],
    )
    adapter = HTTPAdapter(max_retries=retry, pool_connections=4, pool_maxsize=4)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers.update(XQ_HEADERS)
    session.cookies.update(_parse_cookie_string(config.cookie_string))
    session.headers["Referer"] = f"https://xueqiu.com/p/update?action=holdings&symbol={config.portfolio_code}"
    return session


def _looks_like_login_page(resp: requests.Response) -> bool:
    text = resp.text[:2000]
    lowered = text.lower()
    return ("login" in lowered or "登录" in text) and "cube_symbol" not in lowered


def check_login_state(session: requests.Session, config: XueQiuConfig) -> dict[str, Any]:
    try:
        resp = session.get(
            CURRENT_URL,
            params={"cube_symbol": config.portfolio_code},
            timeout=config.timeout,
        )
        if resp.status_code != 200:
            return {"ok": False, "detail": f"Login check failed, HTTP {resp.status_code}"}
        if _looks_like_login_page(resp):
            return {"ok": False, "detail": "Login page detected, cookie may be expired"}
        payload = resp.json()
        if not isinstance(payload, dict):
            return {"ok": False, "detail": "Unexpected response during login check"}
        if payload.get("error_description"):
            return {"ok": False, "detail": str(payload.get("error_description"))}
        if "last_rb" not in payload:
            return {"ok": False, "detail": "Portfolio holdings not found, cookie may be expired"}
        return {"ok": True, "detail": "Xueqiu login check passed"}
    except Exception as exc:
        return {"ok": False, "detail": f"Login check exception: {exc}"}


def classify_auth_failure(detail: str) -> dict[str, str]:
    text = str(detail or "").strip()
    lowered = text.lower()

    network_markers = (
        "ssl",
        "eof",
        "tls",
        "proxyerror",
        "proxy error",
        "max retries exceeded",
        "read timed out",
        "connecttimeout",
        "connection aborted",
        "connection reset",
        "remote end closed connection",
        "unexpected eof",
    )
    auth_markers = (
        "login page detected",
        "cookie may be expired",
        "portfolio holdings not found",
        "http 401",
        "http 403",
    )

    if any(marker in lowered for marker in network_markers):
        return {
            "kind": "network",
            "message": f"Xueqiu login check failed due to network/TLS issue: {text}",
            "alert_hint": (
                "Please retry later. Refresh config/xueqiu_cookie.txt only if your browser "
                "session is also logged out."
            ),
        }
    if any(marker in lowered for marker in auth_markers):
        return {
            "kind": "auth",
            "message": f"Xueqiu login check failed, cookie may be expired: {text}",
            "alert_hint": "Please refresh config/xueqiu_cookie.txt and retry.",
        }
    return {
        "kind": "unknown",
        "message": f"Xueqiu login check failed: {text}",
        "alert_hint": "Please check cookie, network connectivity and Xueqiu API status.",
    }


def search_stock(session: requests.Session, code: str, market: str, timeout: int) -> dict[str, Any]:
    code = normalize_symbol(code)
    candidates = [code]
    if code.startswith("5"):
        candidates.append(f"SH{code}")
    elif code.startswith(("1", "3")):
        candidates.append(f"SZ{code}")

    markets = []
    if market:
        markets.append(market)
    markets.extend(["cn", ""])

    seen: set[tuple[str, str]] = set()
    for candidate in candidates:
        for market_name in markets:
            key = (candidate, market_name)
            if key in seen:
                continue
            seen.add(key)
            resp = session.get(
                SEARCH_STOCK_URL,
                params={"code": candidate, "size": "30", "key": "47bce5c74f", "market": market_name},
                timeout=timeout,
            )
            resp.raise_for_status()
            payload = resp.json()
            stocks = payload.get("stocks", [])
            if not stocks:
                continue
            stock = stocks[0]
            if stock.get("flag") != 1:
                continue
            return stock

    raise ValueError(f"Symbol not found on Xueqiu: {code}")


def fetch_current_portfolio(session: requests.Session, config: XueQiuConfig) -> dict[str, Any]:
    current_resp = session.get(
        CURRENT_URL,
        params={"cube_symbol": config.portfolio_code},
        timeout=config.timeout,
    )
    current_resp.raise_for_status()
    quote_resp = session.get(
        QUOTE_URL,
        params={"code": config.portfolio_code},
        timeout=config.timeout,
    )
    quote_resp.raise_for_status()

    current_data = current_resp.json()
    quote_data = quote_resp.json()
    net_value = quote_data.get(config.portfolio_code, {}).get("net_value")
    return {
        "current": current_data,
        "quote": quote_data.get(config.portfolio_code, {}),
        "net_value": net_value,
    }


def extract_current_weights_pct(current_portfolio: dict[str, Any], threshold: float = 0.05) -> dict[str, float]:
    last_rb = current_portfolio.get("current", {}).get("last_rb", {})
    holdings = last_rb.get("holdings", []) or []
    weights: dict[str, float] = {}
    for item in holdings:
        symbol = normalize_symbol(item.get("stock_symbol", ""))
        weight = round(float(item.get("weight", 0.0) or 0.0), 2)
        if symbol and weight >= threshold:
            weights[symbol] = weight
    return weights


def build_diff_summary(
    current_weights: dict[str, float],
    target_weights: dict[str, float],
    threshold: float = 0.1,
) -> dict[str, Any]:
    current_weights = {normalize_symbol(sym): float(weight) for sym, weight in current_weights.items()}
    target_weights = {normalize_symbol(sym): float(weight) for sym, weight in target_weights.items()}
    symbols = sorted(set(current_weights) | set(target_weights))
    changes = []

    for symbol in symbols:
        current = round(float(current_weights.get(symbol, 0.0)), 2)
        target = round(float(target_weights.get(symbol, 0.0)), 2)
        delta = round(target - current, 2)
        if abs(delta) < threshold:
            continue
        action = "buy" if delta > 0 else "sell"
        changes.append(
            {
                "symbol": symbol,
                "current_weight": current,
                "target_weight": target,
                "delta": delta,
                "action": action,
            }
        )

    changes.sort(key=lambda item: abs(item["delta"]), reverse=True)
    buy_count = sum(1 for item in changes if item["action"] == "buy")
    sell_count = sum(1 for item in changes if item["action"] == "sell")
    unchanged_count = len(symbols) - len(changes)
    summary_lines = [
        f"{'increase' if item['delta'] > 0 else 'decrease'} {item['symbol']}: "
        f"{item['current_weight']:g}% -> {item['target_weight']:g}% ({item['delta']:+g}%)"
        for item in changes[:12]
    ]

    return {
        "change_count": len(changes),
        "buy_count": buy_count,
        "sell_count": sell_count,
        "unchanged_count": unchanged_count,
        "changes": changes,
        "summary_lines": summary_lines,
        "summary_text": "\n".join(summary_lines) if summary_lines else "Current Xueqiu holdings already match the target closely",
    }


def validate_portfolio(current_portfolio: dict[str, Any], config: XueQiuConfig) -> dict[str, Any]:
    quote = current_portfolio.get("quote", {})
    current = current_portfolio.get("current", {})
    validations = []

    validations.append(
        {
            "name": "portfolio_code",
            "ok": bool(quote) or bool(current),
            "detail": f"Portfolio code {config.portfolio_code}",
        }
    )
    validations.append(
        {
            "name": "net_value",
            "ok": current_portfolio.get("net_value") is not None,
            "detail": f"Current net value {current_portfolio.get('net_value')}",
        }
    )
    holdings = current.get("last_rb", {}).get("holdings", []) or []
    validations.append(
        {
            "name": "holdings",
            "ok": isinstance(holdings, list),
            "detail": f"Current holding count {len(holdings)}",
        }
    )

    return {
        "ok": all(item["ok"] for item in validations),
        "checks": validations,
    }


def normalize_target_weights(
    target_weights: dict[str, float],
    threshold: float,
    weight_step_pct: float,
) -> tuple[dict[str, float], float]:
    positive = {
        str(sym): max(float(weight), 0.0)
        for sym, weight in target_weights.items()
        if float(weight) >= threshold
    }
    total = sum(positive.values())
    if total > 100.0 + 1e-6:
        scale = 100.0 / total
        positive = {sym: round(weight * scale, 2) for sym, weight in positive.items()}
    else:
        positive = {sym: round(weight, 2) for sym, weight in positive.items()}

    return reconcile_weights_pct(
        positive,
        max_total=100.0,
        step_pct=weight_step_pct,
        min_weight_threshold=max(threshold, min(weight_step_pct, 1.0)),
    )


def apply_rebalance_tolerance(
    current_weights: dict[str, float],
    target_weights: dict[str, float],
    tolerance_pct: float,
    min_weight_threshold: float,
    weight_step_pct: float,
) -> tuple[dict[str, float], float, dict[str, Any]]:
    current_weights = round_weights_to_step_pct(
        {normalize_symbol(sym): float(weight) for sym, weight in current_weights.items()},
        step_pct=weight_step_pct,
        min_weight_threshold=min_weight_threshold,
    )
    target_weights = round_weights_to_step_pct(
        {normalize_symbol(sym): float(weight) for sym, weight in target_weights.items()},
        step_pct=weight_step_pct,
        min_weight_threshold=min_weight_threshold,
    )
    symbols = sorted(set(current_weights) | set(target_weights))

    adjusted: dict[str, float] = {}
    skipped_changes = []
    actionable_changes = []

    for symbol in symbols:
        current = round(float(current_weights.get(symbol, 0.0)), 2)
        target = round(float(target_weights.get(symbol, 0.0)), 2)
        delta = round(target - current, 2)

        if abs(delta) <= tolerance_pct:
            chosen_weight = current
            if abs(delta) > 0:
                skipped_changes.append(
                    {
                        "symbol": symbol,
                        "current_weight": current,
                        "target_weight": target,
                        "delta": delta,
                    }
                )
        else:
            chosen_weight = target
            actionable_changes.append(
                {
                    "symbol": symbol,
                    "current_weight": current,
                    "target_weight": target,
                    "delta": delta,
                }
            )

        if chosen_weight >= min_weight_threshold:
            adjusted[symbol] = round(chosen_weight, 2)

    total = round(sum(adjusted.values()), 2)
    if total > 100.0 + 1e-6:
        scale = 100.0 / total
        adjusted = {sym: round(weight * scale, 2) for sym, weight in adjusted.items()}
    adjusted, cash = reconcile_weights_pct(
        adjusted,
        max_total=100.0,
        step_pct=weight_step_pct,
        min_weight_threshold=min_weight_threshold,
    )
    tolerance_summary = {
        "tolerance_pct": round(float(tolerance_pct), 2),
        "skipped_change_count": len(skipped_changes),
        "actionable_change_count": len(actionable_changes),
        "skipped_changes": skipped_changes,
        "summary_text": (
            f"Skipped {len(skipped_changes)} small changes within {tolerance_pct:.2f}% tolerance"
            if skipped_changes
            else f"No changes were filtered by the {tolerance_pct:.2f}% tolerance"
        ),
    }
    return adjusted, cash, tolerance_summary


def build_holdings_payload(session: requests.Session, config: XueQiuConfig, weights_pct: dict[str, float]) -> list[dict[str, Any]]:
    holdings = []
    for code, weight in weights_pct.items():
        stock = search_stock(session, code, config.portfolio_market, config.timeout)
        holdings.append(
            {
                "code": stock["code"],
                "name": stock["name"],
                "flag": stock["flag"],
                "current": stock["current"],
                "chg": stock.get("chg"),
                "percent": str(stock.get("percent", "")),
                "stock_id": stock["stock_id"],
                "ind_id": stock.get("ind_id"),
                "ind_name": stock.get("ind_name"),
                "ind_color": stock.get("ind_color"),
                "textname": stock["name"],
                "segment_name": stock.get("ind_name"),
                "weight": round(float(weight), 2),
                "url": "/S/" + stock["code"],
                "proactive": True,
                "price": str(stock["current"]),
            }
        )
    return holdings


def build_rebalance_plan(signal: dict, config_dir: Path) -> dict[str, Any]:
    config = load_config(config_dir)
    session = create_session(config)
    auth_check = check_login_state(session, config)
    if not auth_check["ok"]:
        raise PermissionError(auth_check["detail"])

    current_portfolio = fetch_current_portfolio(session, config)
    quote = current_portfolio.get("quote", {})
    validation = validate_portfolio(current_portfolio, config)
    normalized_weights, _ = normalize_target_weights(
        signal["target_weights"],
        config.weight_threshold,
        config.weight_step_pct,
    )
    current_weights = extract_current_weights_pct(current_portfolio, threshold=config.weight_threshold)
    rounded_current_weights = round_weights_to_step_pct(
        current_weights,
        step_pct=config.weight_step_pct,
        min_weight_threshold=config.weight_threshold,
    )
    adjusted_weights, cash, tolerance_summary = apply_rebalance_tolerance(
        current_weights=rounded_current_weights,
        target_weights=normalized_weights,
        tolerance_pct=config.rebalance_tolerance_pct,
        min_weight_threshold=config.weight_threshold,
        weight_step_pct=config.weight_step_pct,
    )
    diff_summary = build_diff_summary(
        rounded_current_weights,
        adjusted_weights,
        threshold=max(config.weight_threshold, config.weight_step_pct / 2),
    )
    holdings = build_holdings_payload(session, config, adjusted_weights)
    comment = config.comment_template.format(
        signal_date=signal["signal_date"],
        exec_date=signal["exec_date"],
    )

    return {
        "portfolio_code": config.portfolio_code,
        "portfolio_market": config.portfolio_market,
        "signal_date": signal["signal_date"],
        "exec_date": signal["exec_date"],
        "market_status": signal.get("market_status"),
        "comment": comment,
        "cash": cash,
        "auth_check": auth_check,
        "validation": validation,
        "current_weights_pct": rounded_current_weights,
        "raw_target_weights_pct": normalized_weights,
        "target_weights_pct": adjusted_weights,
        "weight_step_pct": config.weight_step_pct,
        "rebalance_tolerance_pct": config.rebalance_tolerance_pct,
        "tolerance_summary": tolerance_summary,
        "diff_summary": diff_summary,
        "holdings": holdings,
        "current_portfolio": current_portfolio,
        "quote_summary": {
            "name": quote.get("name"),
            "net_value": safe_float(quote.get("net_value")),
            "daily_gain": safe_float(quote.get("daily_gain")),
            "monthly_gain": safe_float(quote.get("monthly_gain")),
            "total_gain": safe_float(quote.get("total_gain")),
            "annualized_gain": safe_float(quote.get("annualized_gain")),
        },
        "request_data": {
            "cash": cash,
            "holdings": json.dumps(holdings, ensure_ascii=False),
            "cube_symbol": config.portfolio_code,
            "segment": "true",
            "comment": comment,
        },
    }


def save_plan(plan: dict[str, Any], results_dir: Path) -> Path:
    results_dir.mkdir(parents=True, exist_ok=True)
    latest_path = results_dir / "xueqiu_rebalance_plan_latest.json"
    dated_path = results_dir / f"xueqiu_rebalance_plan_{plan['signal_date']}.json"
    payload = json.dumps(plan, ensure_ascii=False, indent=2)
    latest_path.write_text(payload, encoding="utf-8")
    dated_path.write_text(payload, encoding="utf-8")
    return latest_path


def append_sync_history(record: dict[str, Any], results_dir: Path) -> None:
    history_path = results_dir / "xueqiu_sync_history.jsonl"
    with open(history_path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def sync_signal(signal: dict, config_dir: Path, results_dir: Path, execute: bool = False) -> dict[str, Any]:
    try:
        plan = build_rebalance_plan(signal, config_dir)
    except PermissionError as exc:
        failure = classify_auth_failure(str(exc))
        result = {
            "ok": False,
            "execute": execute,
            "portfolio_code": None,
            "cash": None,
            "holding_count": 0,
            "auth_check": {"ok": False, "detail": str(exc)},
            "validation": {"ok": False, "checks": []},
            "quote_summary": {},
            "tolerance_summary": {},
            "diff_summary": {"change_count": 0, "summary_text": "No rebalance plan created"},
            "message": failure["message"],
            "alert_hint": failure["alert_hint"],
            "failure_kind": failure["kind"],
        }
        append_sync_history(
            {
                "ts": signal["signal_date"],
                "execute": execute,
                **result,
            },
            results_dir,
        )
        return result

    plan_path = save_plan(plan, results_dir)
    result = {
        "ok": bool(plan["validation"]["ok"]),
        "execute": execute,
        "plan_path": str(plan_path),
        "portfolio_code": plan["portfolio_code"],
        "cash": plan["cash"],
        "holding_count": len(plan["holdings"]),
        "auth_check": plan.get("auth_check", {}),
        "validation": plan["validation"],
        "quote_summary": plan.get("quote_summary", {}),
        "rebalance_tolerance_pct": plan.get("rebalance_tolerance_pct"),
        "tolerance_summary": plan.get("tolerance_summary", {}),
        "diff_summary": plan["diff_summary"],
        "message": "Xueqiu rebalance plan generated only",
    }

    if execute:
        if not plan["validation"]["ok"]:
            result["message"] = "Xueqiu portfolio validation failed, live submission blocked"
            result["alert_hint"] = "Please check portfolio code, current holdings and Xueqiu API status"
            append_sync_history(
                {
                    "ts": signal["signal_date"],
                    "execute": execute,
                    **result,
                },
                results_dir,
            )
            return result

        if plan["diff_summary"].get("change_count", 0) == 0:
            result["ok"] = True
            result["message"] = (
                f"All Xueqiu holding changes are within {plan.get('rebalance_tolerance_pct', 1.0):.2f}%, "
                "live submission skipped"
            )
            result["alert_hint"] = ""
            append_sync_history(
                {
                    "ts": signal["signal_date"],
                    "execute": execute,
                    **result,
                },
                results_dir,
            )
            return result

        config = load_config(config_dir)
        session = create_session(config)
        try:
            resp = session.post(REBALANCE_URL, data=plan["request_data"], timeout=config.timeout)
        except Exception as exc:
            failure = classify_auth_failure(str(exc))
            result.update(
                {
                    "ok": False,
                    "message": f"Xueqiu rebalance request failed: {exc}",
                    "alert_hint": failure["alert_hint"],
                    "failure_kind": failure["kind"],
                }
            )
            append_sync_history(
                {
                    "ts": signal["signal_date"],
                    "execute": execute,
                    **result,
                },
                results_dir,
            )
            return result
        try:
            payload = resp.json()
        except Exception:
            payload = {"raw_text": resp.text}

        ok = resp.status_code == 200 and "error_description" not in payload
        result.update(
            {
                "http_status": resp.status_code,
                "response": payload,
                "ok": ok,
                "message": "Xueqiu rebalance submitted successfully" if ok else "Xueqiu rebalance submission failed",
                "alert_hint": "" if ok else "Please check cookie, portfolio code and Xueqiu API status",
            }
        )

    append_sync_history(
        {
            "ts": signal["signal_date"],
            "execute": execute,
            **result,
        },
        results_dir,
    )
    return result
