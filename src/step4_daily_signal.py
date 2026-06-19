"""
=============================================================================
Step 4: 每日调仓信号生成 + 飞书机器人推送
=============================================================================
功能:
  1. 加载最新数据（step1 增量更新）
  2. 用 step2 的策略引擎计算今日信号
  3. 与昨日持仓对比，生成调仓指令（按百分比）
  4. 通过飞书 Webhook 推送调仓通知

运行:
  python step4_daily_signal.py                  # 手动运行
  python step4_daily_signal.py --dry-run        # 只看信号不推送
  python step4_daily_signal.py --setup-webhook  # 配置飞书 Webhook URL

定时任务（每日 15:10 自动运行）:
  15:00 A股收盘 → 15:10 拉取当日数据 → 生成信号 → 推送飞书
  收到信号后，在次日开盘前（09:25-09:30）按指令执行调仓
=============================================================================
"""

import sys
import os
import json
import logging
import subprocess
import time
import warnings
from pathlib import Path
from datetime import datetime, timedelta
from typing import Any

if sys.platform == "win32":
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

import numpy as np
import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

warnings.filterwarnings("ignore")

# ── 路径 ──────────────────────────────────────────────────────────────────────
SCRIPT_DIR  = Path(__file__).resolve().parent
BASE_DIR    = SCRIPT_DIR.parent if SCRIPT_DIR.name == "src" else SCRIPT_DIR
SRC_DIR     = SCRIPT_DIR if SCRIPT_DIR.name == "src" else BASE_DIR
CACHE_DIR   = BASE_DIR / "cache"
QFQ_DIR     = CACHE_DIR / "qfq"
RESULTS_DIR = BASE_DIR / "results"
CONFIG_DIR  = BASE_DIR / "config"
CONFIG_DIR.mkdir(parents=True, exist_ok=True)

WEBHOOK_FILE = CONFIG_DIR / "feishu_webhook.txt"
DOWNLOAD_SUMMARY_PATH = RESULTS_DIR / "step1_download_summary.json"

# ── 日志 ──────────────────────────────────────────────────────────────────────
LOG_FILE = RESULTS_DIR / "daily_signal.log"
RESULTS_DIR.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(LOG_FILE, encoding="utf-8", mode="a"),
    ],
)
logger = logging.getLogger(__name__)

PRACTICAL_WEIGHT_STEP_PCT = 1.0
PRACTICAL_REBALANCE_TOLERANCE_PCT = 3.5
PRACTICAL_MIN_WEIGHT_PCT = 0.5
INTRADAY_REBALANCE_WINDOW = "14:30-14:50"
INTRADAY_MIN_COVERAGE_PCT = 90.0
CLOSE_DATA_MIN_COVERAGE_PCT = 80.0
INTRADAY_QUOTE_URL = "https://push2.eastmoney.com/api/qt/stock/get"
INTRADAY_QUOTE_FIELDS = "f43,f44,f45,f46,f47,f48,f57,f58,f60"


def run_pre_signal_refresh() -> bool:
    """Refresh daily close data and backtest outputs before generating a signal."""
    print("\n[0/3] 刷新收盘数据与回测结果...")
    steps = ["step1_data_download.py", "step2_backtest.py"]
    for script_name in steps:
        cmd = [sys.executable, str(SRC_DIR / script_name)]
        print(f"  Run: {script_name}")
        result = subprocess.run(cmd, cwd=BASE_DIR)
        if result.returncode != 0:
            print(f"  ❌ {script_name} failed, exit code: {result.returncode}")
            return False
    print("  ✅ 数据与回测结果已刷新")
    return True


# ──────────────────────────────────────────────────────────────────────────────
# 飞书 Webhook 管理
# ──────────────────────────────────────────────────────────────────────────────

def get_webhook_url() -> str | None:
    """读取保存的飞书 Webhook URL"""
    if WEBHOOK_FILE.exists():
        url = WEBHOOK_FILE.read_text(encoding="utf-8").strip()
        if url:
            return url
    return None


def setup_webhook():
    """交互式配置飞书 Webhook URL"""
    print("\n" + "=" * 60)
    print("  配置飞书机器人 Webhook")
    print("=" * 60)
    print("""
  1. 打开飞书群聊 → 群设置 → 群机器人 → 添加机器人
  2. 选择「自定义机器人」
  3. 复制飞书机器人 Webhook 地址
  4. 粘贴到下面
""")
    url = input("  请输入 Webhook URL: ").strip()
    if not url.startswith("https://open.feishu.cn/open-apis/bot/v2/hook/"):
        print("  ❌ URL 格式不正确，应该以 https://open.feishu.cn/open-apis/bot/v2/hook/ 开头")
        return False

    # 测试连接
    try:
        resp = requests.post(url, json={
            "msg_type": "interactive",
            "card": {
                "header": {"title": {"tag": "plain_text", "content": "✅ 飞书机器人连接成功"}},
                "elements": [{"tag": "div", "text": {"tag": "lark_md", "content": "ETF量化调仓信号已就绪，将在每个交易日收盘后自动推送。"}}]
            }
        }, timeout=10)
        data = resp.json()
        if data.get("code") == 0 or resp.status_code == 200:
            WEBHOOK_FILE.write_text(url, encoding="utf-8")
            print("  ✅ 飞书机器人配置成功！")
            return True
        else:
            print(f"  ❌ 发送失败: {data}")
            return False
    except Exception as e:
        print(f"  ❌ 连接失败: {e}")
        return False


def setup_xueqiu():
    from xueqiu_adapter import ensure_local_files

    paths = ensure_local_files(CONFIG_DIR)
    print("\n" + "=" * 60)
    print("  雪球组合适配层已初始化")
    print("=" * 60)
    print(f"  配置文件: {paths['config_path']}")
    print(f"  Cookie 文件: {paths['cookie_path']}")
    print(f"  配置模板: {paths['template_path']}")
    print(f"  Cookie 模板: {paths['cookie_template_path']}")
    print("\n  下一步:")
    print("  1. 在 xueqiu_config.json 填写 portfolio_code")
    print("  2. 在 xueqiu_cookie.txt 粘贴你本机有效的雪球 cookie")
    print("  3. 先运行: python step4_daily_signal.py --xq-dry-run")
    print("  4. 确认无误后再运行: python step4_daily_signal.py --xq-sync")


def send_feishu_message(webhook_url: str, card: dict) -> bool:
    """发送飞书消息（卡片格式）"""
    retry_delays = [3, 8, 15]
    for attempt in range(len(retry_delays) + 1):
        try:
            resp = requests.post(
                webhook_url,
                json={"msg_type": "interactive", "card": card},
                timeout=15,
            )
            data = resp.json()
            if data.get("code") == 0:
                logger.info("飞书推送成功")
                return True

            if data.get("code") == 11232 and attempt < len(retry_delays):
                wait_seconds = retry_delays[attempt]
                logger.warning("飞书触发频率限制，%s 秒后重试: %s", wait_seconds, data)
                time.sleep(wait_seconds)
                continue

            logger.error("飞书推送失败: %s", data)
            return False
        except Exception as e:
            logger.error("飞书推送异常: %s", e)
            return False

    return False


# ──────────────────────────────────────────────────────────────────────────────
# 导入 step2 的策略引擎
# ──────────────────────────────────────────────────────────────────────────────

def import_strategy_engine():
    """从 step2_backtest.py 导入策略计算函数"""
    # 添加项目目录到 path
    sys.path.insert(0, str(SRC_DIR))
    import step2_backtest as s2
    return s2


# ──────────────────────────────────────────────────────────────────────────────
# 数据加载（增量更新）
# ──────────────────────────────────────────────────────────────────────────────

def load_latest_data(s2) -> tuple:
    """加载最新价格和成交量数据"""
    price_qfq = s2.load_price_matrix(QFQ_DIR, "close")
    volume = s2.load_volume_matrix(QFQ_DIR)
    return price_qfq, volume


def create_intraday_session() -> requests.Session:
    session = requests.Session()
    retry = Retry(
        total=3,
        connect=3,
        read=3,
        backoff_factor=1.0,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET", "HEAD"],
    )
    adapter = HTTPAdapter(max_retries=retry, pool_connections=8, pool_maxsize=8)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers.update(
        {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
            ),
            "Referer": "https://quote.eastmoney.com/",
            "Accept": "*/*",
        }
    )
    return session


def symbol_to_secid(symbol: str) -> str:
    text = str(symbol).strip()
    if text.startswith(("0", "1", "2", "3")):
        return f"0.{text}"
    return f"1.{text}"


def decode_quote_price(value) -> float | None:
    try:
        raw = float(value)
    except (TypeError, ValueError):
        return None
    if raw <= 0:
        return None
    return round(raw / 1000.0, 6)


def fetch_intraday_snapshot(symbols: list[str]) -> dict[str, Any]:
    session = create_intraday_session()
    quotes: dict[str, dict[str, float]] = {}
    failed: list[str] = []

    for sym in symbols:
        try:
            resp = session.get(
                INTRADAY_QUOTE_URL,
                params={"secid": symbol_to_secid(sym), "fields": INTRADAY_QUOTE_FIELDS},
                timeout=12,
            )
            resp.raise_for_status()
            payload = resp.json()
            data = payload.get("data", {}) if isinstance(payload, dict) else {}
            close_px = decode_quote_price(data.get("f43"))
            if close_px is None:
                failed.append(sym)
                continue
            quotes[sym] = {
                "close": close_px,
                "open": decode_quote_price(data.get("f46")) or close_px,
                "high": decode_quote_price(data.get("f44")) or close_px,
                "low": decode_quote_price(data.get("f45")) or close_px,
                "prev_close": decode_quote_price(data.get("f60")) or close_px,
                "volume": float(data.get("f47") or 0.0),
                "amount": float(data.get("f48") or 0.0),
            }
        except Exception as exc:
            logger.warning("盘中快照获取失败 %s: %s", sym, exc)
            failed.append(sym)

    snapshot_time = datetime.now()
    return {
        "quotes": quotes,
        "summary": {
            "mode": "intraday",
            "snapshot_time": snapshot_time.strftime("%Y-%m-%d %H:%M:%S"),
            "quote_count": len(quotes),
            "failed_count": len(failed),
            "failed_symbols": failed,
            "coverage_pct": round(len(quotes) / max(len(symbols), 1) * 100, 2),
        },
    }


def apply_intraday_snapshot(
    price_qfq: pd.DataFrame,
    volume: pd.DataFrame,
    snapshot: dict[str, Any],
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    quotes = snapshot.get("quotes", {})
    summary = dict(snapshot.get("summary", {}))
    if not quotes:
        raise RuntimeError("No intraday ETF quotes were captured")

    signal_date = pd.Timestamp(datetime.now().date())
    latest_history_date = pd.Timestamp(price_qfq.index[-1]).normalize() if not price_qfq.empty else signal_date
    price_intraday = price_qfq.copy()
    volume_intraday = volume.copy()

    if signal_date not in price_intraday.index:
        price_intraday.loc[signal_date] = np.nan
    if signal_date not in volume_intraday.index:
        volume_intraday.loc[signal_date] = np.nan

    for sym, item in quotes.items():
        if sym not in price_intraday.columns:
            continue
        price_intraday.loc[signal_date, sym] = float(item.get("close", np.nan))
        if sym in volume_intraday.columns:
            volume_intraday.loc[signal_date, sym] = float(item.get("volume", np.nan))

    price_intraday = price_intraday.sort_index()
    volume_intraday = volume_intraday.sort_index()
    summary.update(
        {
            "signal_date": signal_date.strftime("%Y-%m-%d"),
            "base_history_date": latest_history_date.strftime("%Y-%m-%d"),
            "execution_window": INTRADAY_REBALANCE_WINDOW,
        }
    )
    return price_intraday, volume_intraday, summary


def compute_live_portfolio_return(price_qfq: pd.DataFrame, current_w: dict) -> tuple[float, float | None]:
    """Estimate today's portfolio return using current weights and the latest close-to-close move."""
    if price_qfq.empty or len(price_qfq.index) < 2 or not current_w:
        return 0.0, None

    latest_returns = price_qfq.pct_change().iloc[-1].fillna(0.0)
    portfolio_return = 0.0
    for sym, weight in current_w.items():
        portfolio_return += weight * float(latest_returns.get(sym, 0.0))

    portfolio_value = None
    portfolio_path = RESULTS_DIR / "portfolio.csv"
    if portfolio_path.exists():
        try:
            pf_df = pd.read_csv(portfolio_path, index_col=0, parse_dates=True, encoding="utf-8-sig")
            if not pf_df.empty and "total_value" in pf_df.columns:
                portfolio_value = float(pf_df["total_value"].iloc[-1])
        except Exception:
            portfolio_value = None

    est_pnl = portfolio_value * portfolio_return if portfolio_value is not None else None
    return float(portfolio_return), est_pnl


def load_download_summary() -> dict:
    if not DOWNLOAD_SUMMARY_PATH.exists():
        return {}

    try:
        with open(DOWNLOAD_SUMMARY_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        logger.warning("读取 step1 下载摘要失败: %s", e)
        return {}


def build_download_status(signal_date: pd.Timestamp, download_summary: dict) -> dict:
    signal_date_str = pd.Timestamp(signal_date).strftime("%Y-%m-%d")
    if not download_summary:
        return {
            "label": "未找到下载摘要",
            "ok": False,
            "signal_uses_latest_data": False,
            "detail": "step1_download_summary.json 不存在，无法确认今日数据下载状态",
        }

    expected_latest_date = download_summary.get("expected_latest_date")
    reference_latest_date = download_summary.get("reference_latest_date")
    failed_codes = download_summary.get("failed_codes", [])
    stale_codes = download_summary.get("stale_codes", [])
    stale_success_codes = download_summary.get("stale_success_codes", stale_codes)
    missing_codes = download_summary.get("missing_codes", [])
    success_count = int(download_summary.get("success_count", 0))
    cached_count = int(download_summary.get("cached_count", 0))
    failed_count = int(download_summary.get("failed_count", 0))
    fresh_count = int(download_summary.get("fresh_count", download_summary.get("updated_to_reference_count", 0)))
    stale_success_count = int(download_summary.get("stale_success_count", len(stale_success_codes)))
    pool_size = int(download_summary.get("pool_size", 0))
    live_pool_size = max(pool_size - len(missing_codes), 1)
    coverage_pct = fresh_count / live_pool_size * 100.0

    expected_or_reference_date = expected_latest_date or reference_latest_date
    signal_uses_latest_data = expected_or_reference_date == signal_date_str and fresh_count > 0
    all_updated = fresh_count >= max(pool_size - len(missing_codes), 0)
    enough_for_live_sync = signal_uses_latest_data and failed_count == 0 and coverage_pct >= CLOSE_DATA_MIN_COVERAGE_PCT

    if failed_count == 0 and not stale_success_codes and not missing_codes and signal_uses_latest_data and all_updated:
        label = "今日数据下载成功"
        ok = True
    elif signal_uses_latest_data and failed_count == 0 and coverage_pct >= CLOSE_DATA_MIN_COVERAGE_PCT:
        label = "数据基本可用，但存在滞后标的"
        ok = True
    elif signal_uses_latest_data and failed_count == 0:
        label = "数据可参考，但覆盖率不足"
        ok = False
    else:
        label = "今日数据下载需复核"
        ok = False

    parts = [
        f"下载写入 {success_count}",
        f"缓存 {cached_count}",
        f"失败 {failed_count}",
        f"应更新至 {expected_or_reference_date or 'N/A'}",
        f"当日完整 {fresh_count}/{pool_size}",
        f"滞后可用 {stale_success_count}",
        f"参考最新日 {reference_latest_date or 'N/A'}",
        f"信号日 {signal_date_str}",
        f"覆盖率 {coverage_pct:.1f}%",
    ]
    if stale_success_codes:
        parts.append("滞后: " + ",".join(stale_success_codes[:6]))
    if failed_codes:
        parts.append("失败: " + ",".join(failed_codes[:6]))
    if missing_codes:
        parts.append("缺失: " + ",".join(missing_codes[:6]))

    return {
        "label": label,
        "ok": ok,
        "signal_uses_latest_data": signal_uses_latest_data,
        "coverage_pct": round(coverage_pct, 2),
        "enough_for_live_sync": enough_for_live_sync,
        "expected_latest_date": expected_or_reference_date,
        "reference_latest_date": reference_latest_date,
        "detail": " | ".join(parts),
    }


def round_weights_to_step_pct(
    weights_pct: dict[str, float],
    step_pct: float = PRACTICAL_WEIGHT_STEP_PCT,
    min_weight_pct: float = PRACTICAL_MIN_WEIGHT_PCT,
) -> dict[str, float]:
    rounded: dict[str, float] = {}
    for sym, weight in weights_pct.items():
        pct = float(weight)
        if pct <= 0:
            continue
        stepped = round(pct / step_pct) * step_pct
        if stepped >= min_weight_pct:
            rounded[str(sym)] = round(stepped, 4)
    return rounded


def quantize_weights_to_step_pct(
    weights_pct: dict[str, float],
    step_pct: float = PRACTICAL_WEIGHT_STEP_PCT,
    total_pct: float = 100.0,
    min_weight_pct: float = PRACTICAL_MIN_WEIGHT_PCT,
) -> dict[str, float]:
    positive = {
        str(sym): max(float(weight), 0.0)
        for sym, weight in weights_pct.items()
        if float(weight) > 0
    }
    if not positive:
        return {}

    total = sum(positive.values())
    if total <= 0:
        return {}

    scaled = {sym: (weight / total) * total_pct for sym, weight in positive.items()}
    total_units = int(round(total_pct / step_pct))

    unit_rows = []
    assigned_units = 0
    for sym, pct in scaled.items():
        raw_units = pct / step_pct
        floor_units = int(raw_units)
        assigned_units += floor_units
        unit_rows.append(
            {
                "symbol": sym,
                "units": floor_units,
                "remainder": raw_units - floor_units,
                "target_pct": pct,
            }
        )

    remaining_units = total_units - assigned_units
    if remaining_units > 0:
        unit_rows.sort(key=lambda item: (-item["remainder"], -item["target_pct"], item["symbol"]))
        for idx in range(remaining_units):
            unit_rows[idx % len(unit_rows)]["units"] += 1
    elif remaining_units < 0:
        unit_rows.sort(key=lambda item: (item["remainder"], item["target_pct"], item["symbol"]))
        need_remove = -remaining_units
        for item in unit_rows:
            if need_remove <= 0:
                break
            removable = min(item["units"], need_remove)
            item["units"] -= removable
            need_remove -= removable

    quantized: dict[str, float] = {}
    for item in unit_rows:
        pct = round(item["units"] * step_pct, 4)
        if pct >= min_weight_pct:
            quantized[item["symbol"]] = pct
    return quantized


def apply_practical_rebalance_tolerance(
    current_weights_pct: dict[str, float],
    target_weights_pct: dict[str, float],
    tolerance_pct: float = PRACTICAL_REBALANCE_TOLERANCE_PCT,
    step_pct: float = PRACTICAL_WEIGHT_STEP_PCT,
    min_weight_pct: float = PRACTICAL_MIN_WEIGHT_PCT,
) -> tuple[dict[str, float], dict[str, Any]]:
    rounded_current = round_weights_to_step_pct(
        current_weights_pct,
        step_pct=step_pct,
        min_weight_pct=min_weight_pct,
    )
    quantized_target = quantize_weights_to_step_pct(
        target_weights_pct,
        step_pct=step_pct,
        total_pct=100.0,
        min_weight_pct=min_weight_pct,
    )

    adjusted: dict[str, float] = {}
    actionable_symbols: list[str] = []
    skipped_changes = []

    all_symbols = sorted(set(rounded_current) | set(quantized_target))
    for sym in all_symbols:
        curr = rounded_current.get(sym, 0.0)
        targ = quantized_target.get(sym, 0.0)
        delta = round(targ - curr, 4)
        if abs(delta) <= tolerance_pct:
            chosen = curr
            if abs(delta) > 0:
                skipped_changes.append(
                    {
                        "symbol": sym,
                        "current_weight": curr,
                        "target_weight": targ,
                        "delta": delta,
                    }
                )
        else:
            chosen = targ
            actionable_symbols.append(sym)

        if chosen >= min_weight_pct:
            adjusted[sym] = round(chosen, 4)

    desired_units = int(round(100.0 / step_pct))
    current_units = int(round(sum(adjusted.values()) / step_pct))
    unit_gap = desired_units - current_units

    candidate_symbols = actionable_symbols or sorted(
        adjusted,
        key=lambda sym: (-quantized_target.get(sym, 0.0), sym),
    )
    if unit_gap > 0 and candidate_symbols:
        order = sorted(candidate_symbols, key=lambda sym: (-quantized_target.get(sym, 0.0), sym))
        idx = 0
        while unit_gap > 0 and order:
            sym = order[idx % len(order)]
            adjusted[sym] = round(adjusted.get(sym, 0.0) + step_pct, 4)
            unit_gap -= 1
            idx += 1
    elif unit_gap < 0 and candidate_symbols:
        order = sorted(candidate_symbols, key=lambda sym: (-adjusted.get(sym, 0.0), sym))
        idx = 0
        guard = 0
        while unit_gap < 0 and order and guard < 1000:
            sym = order[idx % len(order)]
            if adjusted.get(sym, 0.0) >= step_pct:
                adjusted[sym] = round(adjusted.get(sym, 0.0) - step_pct, 4)
                if adjusted[sym] < min_weight_pct:
                    adjusted.pop(sym, None)
                    order = [item for item in order if item != sym]
                    idx = 0
                else:
                    idx += 1
                unit_gap += 1
            else:
                order = [item for item in order if item != sym]
                idx = 0
            guard += 1

    adjusted = {
        sym: round(weight, 4)
        for sym, weight in adjusted.items()
        if weight >= min_weight_pct
    }
    adjusted = quantize_weights_to_step_pct(
        adjusted,
        step_pct=step_pct,
        total_pct=100.0,
        min_weight_pct=min_weight_pct,
    )

    summary = {
        "tolerance_pct": tolerance_pct,
        "step_pct": step_pct,
        "skipped_change_count": len(skipped_changes),
        "skipped_changes": skipped_changes,
    }
    return adjusted, summary


# ──────────────────────────────────────────────────────────────────────────────
# 调仓信号生成
# ──────────────────────────────────────────────────────────────────────────────

def generate_today_signal(
    s2,
    price_qfq,
    volume,
    same_day_execute: bool = False,
    signal_context: dict[str, Any] | None = None,
) -> dict:
    """
    生成今日调仓信号
    返回: {
        "signal_date": 信号生成日（T日收盘后）,
        "exec_date": 建议执行日（T+1日收盘前）,
        "current_weights": {代码: 百分比},  # 当前持仓权重
        "target_weights": {代码: 百分比},    # 目标权重
        "changes": [                          # 调仓指令
            {"symbol": "510330", "name": "沪深300ETF", "action": "卖出", "pct": 15.0},
            {"symbol": "159915", "name": "创业板ETF", "action": "买入", "pct": 20.0},
        ],
        "top_scores": [(代码, 名称, 得分), ...],  # 得分排名
        "market_status": "多头/空头",
        "avg_score": float,
    }
    """
    signal_date = price_qfq.index[-1]
    today = signal_date
    signal_context = signal_context or {}
    exec_date = signal_date if same_day_execute else None

    # 计算 T+1 执行日：找 signal_date 之后第一个交易日
    all_dates = price_qfq.index
    if not same_day_execute:
        exec_date = None
    for d in all_dates:
        if exec_date is None and d > signal_date:
            exec_date = d
            break
    # 如果没有下一个交易日（数据截止），用 signal_date + 1 工作日
    if exec_date is None and not same_day_execute:
        from pandas.tseries.offsets import BDay
        exec_date = signal_date + BDay(1)

    logger.info("生成调仓信号: %s, 建议执行日: %s", signal_date.strftime("%Y-%m-%d"), pd.Timestamp(exec_date).strftime("%Y-%m-%d"))

    # 计算全部信号
    all_signals, meta_df = s2.generate_signals(price_qfq, volume)

    # 获取最新一天的目标权重
    if today not in all_signals.index:
        logger.warning("今日 %s 不在信号序列中", today.strftime("%Y-%m-%d"))
        return None

    target_w = all_signals.loc[today].to_dict()
    is_bull = bool(meta_df.loc[today, "_is_bull"]) if today in meta_df.index else True
    avg_score = float(meta_df.loc[today, "_avg_score"]) if today in meta_df.index else 0.0

    # ── 加载当前持仓：优先从 weights.csv（回测引擎输出）读取最新一行 ─────────
    weights_path = RESULTS_DIR / "weights.csv"
    current_w = {}   # 格式：{symbol: 小数比例}
    current_w_date = None

    if weights_path.exists():
        try:
            w_df = pd.read_csv(weights_path, index_col=0, parse_dates=True, encoding="utf-8-sig")
            if not w_df.empty:
                last_row = w_df.iloc[-1]
                current_w_date = w_df.index[-1]
                for col in w_df.columns:
                    if col == "cash_pct":
                        continue
                    val = last_row.get(col, 0)
                    if val and val > 0.01:          # weights.csv 里存的是 百分比(如12.5)
                        current_w[col] = val / 100  # 转成小数
                logger.info("从 weights.csv 加载当前持仓（%s），共 %d 只",
                            current_w_date.strftime("%Y-%m-%d") if current_w_date else "?",
                            len(current_w))
        except Exception as e:
            logger.warning("读取 weights.csv 失败，回退到 last_signal.json: %s", e)

    # 若 weights.csv 不可用，回退到 last_signal.json
    if not current_w:
        prev_signal_path = RESULTS_DIR / "last_signal.json"
        if prev_signal_path.exists():
            try:
                with open(prev_signal_path, encoding="utf-8") as f:
                    prev_data = json.load(f)
                raw_w = prev_data.get("target_weights", {})
                # last_signal.json 存的是小数（0~1），直接用
                current_w = {k: v for k, v in raw_w.items() if v > 0.001}
                logger.info("从 last_signal.json 加载当前持仓，共 %d 只", len(current_w))
            except Exception:
                pass

    portfolio_daily_return, portfolio_estimated_pnl = compute_live_portfolio_return(price_qfq, current_w)
    download_summary = load_download_summary()
    download_status = build_download_status(signal_date, download_summary)
    if same_day_execute:
        snapshot_time = signal_context.get("snapshot_time", "")
        base_history_date = signal_context.get("base_history_date", "")
        quote_count = signal_context.get("quote_count", 0)
        failed_count = signal_context.get("failed_count", 0)
        download_status = {
            "label": "盘中快照已覆盖",
            "ok": quote_count > 0,
            "signal_uses_latest_data": True,
            "reference_latest_date": base_history_date,
            "detail": (
                f"历史基准日 {base_history_date} | 盘中快照 {snapshot_time} | "
                f"成功 {quote_count} | 失败 {failed_count}"
            ),
        }

    current_weights_pct_raw = {k: v * 100 for k, v in current_w.items()}
    target_weights_pct_raw = {k: v * 100 for k, v in target_w.items()}
    practical_current_weights = round_weights_to_step_pct(
        current_weights_pct_raw,
        step_pct=PRACTICAL_WEIGHT_STEP_PCT,
        min_weight_pct=PRACTICAL_MIN_WEIGHT_PCT,
    )
    practical_target_weights, practical_summary = apply_practical_rebalance_tolerance(
        current_weights_pct_raw,
        target_weights_pct_raw,
        tolerance_pct=PRACTICAL_REBALANCE_TOLERANCE_PCT,
        step_pct=PRACTICAL_WEIGHT_STEP_PCT,
        min_weight_pct=PRACTICAL_MIN_WEIGHT_PCT,
    )

    changes = []

    for sym in sorted(practical_current_weights.keys()):
        curr_pct = practical_current_weights.get(sym, 0.0)
        targ_pct = practical_target_weights.get(sym, 0.0)
        if sym not in practical_target_weights or targ_pct < PRACTICAL_MIN_WEIGHT_PCT:
            if curr_pct >= PRACTICAL_WEIGHT_STEP_PCT:
                changes.append({
                    "symbol": sym,
                    "name": s2.P.ETF_NAMES.get(sym, sym),
                    "action": "卖出",
                    "pct": int(round(curr_pct)),
                    "category": s2.P.ETF_CATEGORY.get(sym, "其他"),
                })
        elif curr_pct - targ_pct >= PRACTICAL_WEIGHT_STEP_PCT:
            changes.append({
                "symbol": sym,
                "name": s2.P.ETF_NAMES.get(sym, sym),
                "action": "卖出",
                "pct": int(round(curr_pct - targ_pct)),
                "category": s2.P.ETF_CATEGORY.get(sym, "其他"),
            })

    for sym in sorted(practical_target_weights.keys()):
        targ_pct = practical_target_weights.get(sym, 0.0)
        curr_pct = practical_current_weights.get(sym, 0.0)
        if targ_pct < PRACTICAL_MIN_WEIGHT_PCT:
            continue
        if sym not in practical_current_weights or curr_pct < PRACTICAL_MIN_WEIGHT_PCT:
            changes.append({
                "symbol": sym,
                "name": s2.P.ETF_NAMES.get(sym, sym),
                "action": "买入",
                "pct": int(round(targ_pct)),
                "category": s2.P.ETF_CATEGORY.get(sym, "其他"),
            })
        elif targ_pct - curr_pct >= PRACTICAL_WEIGHT_STEP_PCT:
            changes.append({
                "symbol": sym,
                "name": s2.P.ETF_NAMES.get(sym, sym),
                "action": "买入",
                "pct": int(round(targ_pct - curr_pct)),
                "category": s2.P.ETF_CATEGORY.get(sym, "其他"),
            })

    sell_changes = [c for c in changes if c["action"] == "卖出"]
    buy_changes = [c for c in changes if c["action"] == "买入"]
    changes = sell_changes + buy_changes

    top_scores = []
    for sym in s2.P.ATTACK_POOL:
        if sym in price_qfq.columns and sym in practical_target_weights:
            try:
                score = practical_target_weights[sym]
                if score >= PRACTICAL_MIN_WEIGHT_PCT:
                    top_scores.append((
                        sym,
                        s2.P.ETF_NAMES.get(sym, sym),
                        int(round(score)),
                        s2.P.ETF_CATEGORY.get(sym, "其他"),
                    ))
            except (KeyError, ValueError):
                pass
    top_scores.sort(key=lambda x: x[2], reverse=True)
    top_scores = top_scores[:10]

    result = {
        "signal_date": signal_date.strftime("%Y-%m-%d"),
        "exec_date": pd.Timestamp(exec_date).strftime("%Y-%m-%d"),
        "current_weights": {k: int(round(v)) for k, v in practical_current_weights.items()},
        "target_weights": {k: int(round(v)) for k, v in practical_target_weights.items()},
        "portfolio_daily_return": round(portfolio_daily_return * 100, 4),
        "portfolio_estimated_pnl": round(portfolio_estimated_pnl, 2) if portfolio_estimated_pnl is not None else None,
        "download_status": download_status,
        "changes": changes,
        "top_scores": top_scores,
        "market_status": "多头市场 📈" if is_bull else "空头市场 📉",
        "avg_score": round(avg_score, 3),
        "practical_rebalance": practical_summary,
        "signal_mode": "intraday" if same_day_execute else "close",
        "execution_window": INTRADAY_REBALANCE_WINDOW if same_day_execute else "next_open",
        "signal_context": signal_context,
    }

    result["execution_blocked"] = False
    result["execution_block_reason"] = ""
    if same_day_execute:
        coverage_pct = float(signal_context.get("coverage_pct", 0.0) or 0.0)
        if coverage_pct < INTRADAY_MIN_COVERAGE_PCT:
            result["execution_blocked"] = True
            result["execution_block_reason"] = (
                f"盘中快照覆盖率仅 {coverage_pct:.2f}%，低于 {INTRADAY_MIN_COVERAGE_PCT:.2f}% 要求，"
                "本次仅生成参考信号，不允许正式调仓。"
            )
    elif not download_status.get("enough_for_live_sync", False):
        coverage_pct = float(download_status.get("coverage_pct", 0.0) or 0.0)
        result["execution_blocked"] = True
        result["execution_block_reason"] = (
            f"收盘数据覆盖率仅 {coverage_pct:.1f}%，低于 {CLOSE_DATA_MIN_COVERAGE_PCT:.1f}%；"
            "本次只生成参考信号，禁止正式同步雪球。"
        )

    prev_signal_path = RESULTS_DIR / "last_signal.json"
    save_signal = {
        "signal_date": result["signal_date"],
        "exec_date": result["exec_date"],
        "target_weights": {k: v / 100 for k, v in practical_target_weights.items()},
        "raw_target_weights": target_w,
        "changes": changes,
    }
    with open(prev_signal_path, "w", encoding="utf-8") as f:
        json.dump(save_signal, f, ensure_ascii=False, indent=2)

    daily_return_path = RESULTS_DIR / "daily_portfolio_returns.csv"
    daily_return_row = pd.DataFrame([{
        "date": result["signal_date"],
        "portfolio_daily_return": result["portfolio_daily_return"],
        "portfolio_estimated_pnl": result["portfolio_estimated_pnl"],
    }])
    if daily_return_path.exists():
        try:
            old_df = pd.read_csv(daily_return_path, encoding="utf-8-sig")
            daily_return_row = pd.concat([old_df, daily_return_row], ignore_index=True)
            daily_return_row = daily_return_row.drop_duplicates(subset=["date"], keep="last")
        except Exception:
            pass
    daily_return_row.to_csv(daily_return_path, index=False, encoding="utf-8-sig")

    return result


# ──────────────────────────────────────────────────────────────────────────────
# 飞书消息卡片构建
# ──────────────────────────────────────────────────────────────────────────────

def _display_symbol(symbol: str) -> str:
    text = str(symbol).strip().upper()
    if text.startswith(("SH", "SZ")) and len(text) > 2:
        return text[2:]
    return text


def _display_etf_name(symbol: str, P) -> str:
    sym = _display_symbol(symbol)
    return P.ETF_NAMES.get(sym, P.ETF_NAMES.get(str(symbol), sym))


def _format_holding_lines(weights_pct: dict, P) -> str:
    cleaned = {
        _display_symbol(sym): float(pct)
        for sym, pct in (weights_pct or {}).items()
        if float(pct or 0.0) >= 0.5
    }
    lines = []
    for sym, pct in sorted(cleaned.items(), key=lambda x: -x[1]):
        lines.append(f"**{_display_etf_name(sym, P)}**({sym})  {pct:.0f}%")
    return "\n".join(lines) if lines else "空仓"


def _build_xueqiu_card_display(xq_sync: dict, P) -> dict | None:
    """Use Xueqiu live pre-trade holdings when a Xueqiu plan exists."""
    if not xq_sync:
        return None

    current_weights = xq_sync.get("current_weights_pct") or {}
    target_weights = xq_sync.get("target_weights_pct") or {}
    diff_summary = xq_sync.get("diff_summary") or {}
    xq_changes = diff_summary.get("changes") or []
    if not current_weights and not target_weights:
        return None

    current_w = {_display_symbol(sym): float(pct) for sym, pct in current_weights.items()}
    target_w = {_display_symbol(sym): float(pct) for sym, pct in target_weights.items()}
    is_first = not current_w or all(v < 0.5 for v in current_w.values())

    current_holding_text = "（雪球组合当前空仓）" if is_first else _format_holding_lines(current_w, P)
    target_holding_text = _format_holding_lines(target_w, P)
    if target_holding_text == "空仓":
        target_holding_text = "空仓（全仓现金）"

    if not xq_changes:
        change_text = "✅ 今日无需调仓，保持雪球组合现有仓位"
        has_changes = False
    else:
        sell_lines = []
        buy_lines = []
        for item in xq_changes:
            sym = _display_symbol(item.get("symbol", ""))
            curr = float(item.get("current_weight", current_w.get(sym, 0.0)) or 0.0)
            targ = float(item.get("target_weight", target_w.get(sym, 0.0)) or 0.0)
            delta = float(item.get("delta", targ - curr) or 0.0)
            name = _display_etf_name(sym, P)

            if delta < 0:
                if targ < 0.5:
                    sell_lines.append(f"🔴 **清仓** {name}({sym})  ~~{curr:.0f}%~~ → 0%")
                else:
                    sell_lines.append(f"🟠 **减仓** {name}({sym})  {curr:.0f}% → {targ:.0f}%  (减 {abs(delta):.0f}%)")
            elif delta > 0:
                if curr < 0.5:
                    buy_lines.append(f"🟢 **调入** {name}({sym})  0% → {targ:.0f}%")
                else:
                    buy_lines.append(f"🔵 **加仓** {name}({sym})  {curr:.0f}% → {targ:.0f}%  (加 {delta:.0f}%)")

        change_lines = sell_lines + buy_lines
        if is_first and buy_lines and not sell_lines:
            change_text = "🆕 **首次建仓**:\n" + "\n".join(buy_lines)
        else:
            change_text = "\n".join(change_lines) if change_lines else "✅ 今日无需调仓，保持雪球组合现有仓位"
        has_changes = bool(change_lines)

    return {
        "current_w": current_w,
        "target_w": target_w,
        "is_first": is_first,
        "has_changes": has_changes,
        "current_holding_text": current_holding_text,
        "change_text": change_text,
        "target_holding_text": target_holding_text,
        "source_note": "展示口径: 当前持仓与调仓指令来自雪球组合实时持仓",
    }


def build_signal_card(signal: dict) -> dict:
    """构建飞书消息卡片（含当前持仓 → 目标持仓 + 调仓指令）"""
    from step2_backtest import P

    signal_date_str = signal["signal_date"]
    exec_date_str   = signal["exec_date"]
    market          = signal["market_status"]
    avg_score       = signal["avg_score"]
    portfolio_daily_return = signal.get("portfolio_daily_return", 0.0)
    portfolio_estimated_pnl = signal.get("portfolio_estimated_pnl")
    portfolio_return_source = signal.get("portfolio_return_source", "strategy_estimate")
    download_status = signal.get("download_status", {})
    xq_sync = signal.get("xueqiu_sync", {})
    execution_blocked = bool(signal.get("execution_blocked", False))
    execution_block_reason = str(signal.get("execution_block_reason", "")).strip()
    changes         = signal["changes"]
    top_scores      = signal["top_scores"]
    target_w        = signal["target_weights"]   # {symbol: pct%}
    current_w       = signal.get("current_weights", {})  # {symbol: pct%}
    xq_card_display = _build_xueqiu_card_display(xq_sync, P)

    is_first    = not current_w or all(v < 0.5 for v in current_w.values())
    has_changes = len(changes) > 0

    # ── ① 当前持仓区块 ────────────────────────────────────────────────────────
    if xq_card_display:
        is_first = xq_card_display["is_first"]
        has_changes = xq_card_display["has_changes"]
        current_holding_text = xq_card_display["current_holding_text"]
    elif is_first:
        current_holding_text = "（首次运行，暂无持仓记录）"
    elif current_w:
        lines = []
        for sym, pct in sorted(current_w.items(), key=lambda x: -x[1]):
            if pct >= 0.5:
                name = P.ETF_NAMES.get(sym, sym)
                lines.append(f"**{name}**({sym})  {pct:.0f}%")
        current_holding_text = "\n".join(lines) if lines else "空仓"
    else:
        current_holding_text = "空仓"

    # ── ② 调仓指令区块 ────────────────────────────────────────────────────────
    if xq_card_display:
        change_text = xq_card_display["change_text"]
    elif not has_changes:
        change_text = "✅ 今日无需调仓，保持现有仓位"
    else:
        sell_lines = []
        buy_lines  = []
        for c in changes:
            name = c["name"]
            sym  = c["symbol"]
            pct  = c["pct"]
            curr = current_w.get(sym, 0)
            targ = target_w.get(sym, 0)

            if c["action"] == "卖出":
                if targ < 0.5:
                    # 完全清仓
                    sell_lines.append(f"🔴 **清仓** {name}({sym})  ~~{curr:.0f}%~~ → 0%")
                else:
                    # 减仓
                    sell_lines.append(f"🟠 **减仓** {name}({sym})  {curr:.0f}% → {targ:.0f}%  (减 {pct:.0f}%)")
            else:
                if curr < 0.5:
                    # 新建仓
                    buy_lines.append(f"🟢 **调入** {name}({sym})  0% → {targ:.0f}%")
                else:
                    # 加仓
                    buy_lines.append(f"🔵 **加仓** {name}({sym})  {curr:.0f}% → {targ:.0f}%  (加 {pct:.0f}%)")

        change_lines = sell_lines + buy_lines
        if is_first:
            change_text = "🆕 **首次建仓**:\n" + "\n".join(buy_lines)
        else:
            change_text = "\n".join(change_lines)

    # ── ③ 目标持仓区块（执行后的状态）──────────────────────────────────────────
    if xq_card_display:
        target_holding_text = xq_card_display["target_holding_text"]
    else:
        target_holding_lines = []
        for sym, pct in sorted(target_w.items(), key=lambda x: -x[1]):
            if pct >= 0.5:
                name = P.ETF_NAMES.get(sym, sym)
                target_holding_lines.append(f"**{name}**({sym})  {pct:.0f}%")
        if not target_holding_lines:
            target_holding_text = "空仓（全仓现金）"
        else:
            target_holding_text = "\n".join(target_holding_lines)

    # ── ④ 得分 Top5 ──────────────────────────────────────────────────────────
    score_lines = []
    for sym, name, score, cat in top_scores[:5]:
        score_lines.append(f"{name}: {score:.0f}")
    score_text = "  |  ".join(score_lines) if score_lines else "无数据"

    # ── ⑤ 标题 ───────────────────────────────────────────────────────────────
    if has_changes:
        title    = f"📊 调仓信号 · {exec_date_str} 开盘前执行"
        template = "red"
    else:
        title    = f"✅ 无需调仓 · {exec_date_str}"
        template = "blue"

    pnl_text = f"{portfolio_estimated_pnl:,.0f}" if portfolio_estimated_pnl is not None else "N/A"
    return_source_text = "雪球真实收益" if portfolio_return_source == "xueqiu_quote" else "策略估算收益"
    download_label = download_status.get("label", "未找到下载摘要")
    download_detail = download_status.get("detail", "")
    download_icon = "✅" if download_status.get("ok") else "⚠️"
    latest_data_tag = "已按最新数据生成" if download_status.get("signal_uses_latest_data") else "未确认使用最新数据"

    # ── ⑥ 拼装卡片 ───────────────────────────────────────────────────────────
    xq_diff_summary = xq_sync.get("diff_summary", {})
    xq_validation = xq_sync.get("validation", {})
    xq_icon = "✅" if xq_sync.get("ok") else ("🧪" if xq_sync else "ℹ️")
    xq_mode_text = "已正式同步" if xq_sync.get("execute") else "仅生成计划"
    xq_change_count = xq_diff_summary.get("change_count", 0)
    xq_summary_text = xq_diff_summary.get("summary_text", "未执行雪球同步")
    xq_validation_text = "校验通过" if xq_validation.get("ok") else ("校验未通过" if xq_validation else "未校验")

    card = {
        "header": {
            "title": {"tag": "plain_text", "content": title},
            "template": template,
        },
        "elements": [
            {"tag": "div", "text": {"tag": "lark_md", "content": f"**今日组合收益**: {portfolio_daily_return:+.4f}%  |  **收益来源**: {return_source_text}  |  **估算盈亏**: {pnl_text}"}} ,
            # 市场状态
            {"tag": "div", "text": {"tag": "lark_md", "content": f"**市场状态**: {market}  |  **综合得分**: {avg_score}"}},
            {"tag": "hr"},
            # 当前持仓
            {"tag": "div", "text": {"tag": "lark_md", "content": f"**📦 当前持仓**（{signal_date_str} 收盘时）\n{current_holding_text}"}},
            {"tag": "hr"},
            # 调仓指令
            {"tag": "div", "text": {"tag": "lark_md", "content": f"**📋 调仓指令**\n{change_text}"}},
            {"tag": "hr"},
            # 目标持仓
            {"tag": "div", "text": {"tag": "lark_md", "content": f"**🎯 目标持仓**（执行后）\n{target_holding_text}"}},
            {"tag": "hr"},
            # 得分 Top5
            {"tag": "div", "text": {"tag": "lark_md", "content": f"**🏆 得分 Top 5**\n{score_text}"}},
            # 底部说明
            {"tag": "note", "elements": [
                {"tag": "plain_text", "content": f"信号生成: {signal_date_str} 收盘后 → 请在 {exec_date_str} 开盘前执行"}
            ]},
        ],
    }
    card["elements"].insert(
        1,
        {
            "tag": "div",
            "text": {
                "tag": "lark_md",
                "content": f"**{download_icon} 数据下载**: {download_label}  |  **信号状态**: {latest_data_tag}\n{download_detail}",
            },
        },
    )
    if execution_blocked and execution_block_reason:
        card["elements"].insert(
            2,
            {
                "tag": "div",
                "text": {
                    "tag": "lark_md",
                    "content": f"**⚠️ 执行保护**: {execution_block_reason}",
                },
            },
        )
    if xq_sync:
        card["elements"].insert(
            2,
            {
                "tag": "div",
                "text": {
                    "tag": "lark_md",
                    "content": (
                        f"**{xq_icon} 雪球组合**: {xq_mode_text}  |  **组合代码**: {xq_sync.get('portfolio_code')}  |  "
                        f"**校验**: {xq_validation_text}  |  **变更条数**: {xq_change_count}\n"
                        f"{xq_sync.get('message', '')}\n{xq_summary_text}"
                    ),
                },
            },
        )
    return card


def build_xueqiu_alert_card(signal: dict) -> dict:
    xq_sync = signal.get("xueqiu_sync", {})
    message = xq_sync.get("message", "雪球组合同步失败")
    alert_hint = xq_sync.get("alert_hint", "请检查雪球 cookie、组合代码和接口状态")
    auth_detail = xq_sync.get("auth_check", {}).get("detail", "")
    portfolio_code = xq_sync.get("portfolio_code") or "N/A"
    signal_date = signal.get("signal_date", "")
    exec_date = signal.get("exec_date", "")

    return {
        "header": {
            "title": {"tag": "plain_text", "content": "⚠️ 雪球组合同步告警"},
            "template": "orange",
        },
        "elements": [
            {
                "tag": "div",
                "text": {
                    "tag": "lark_md",
                    "content": (
                        f"**状态**: {message}\n"
                        f"**组合代码**: {portfolio_code}\n"
                        f"**信号日**: {signal_date}  |  **执行日**: {exec_date}\n"
                        f"**检查结果**: {auth_detail or '未返回更多信息'}\n"
                        f"**建议**: {alert_hint}"
                    ),
                },
            }
        ],
    }


def build_intraday_guard_result(signal: dict) -> dict:
    signal_context = signal.get("signal_context", {}) if isinstance(signal.get("signal_context"), dict) else {}
    block_reason = signal.get("execution_block_reason") or ""
    download_status = signal.get("download_status", {}) if isinstance(signal.get("download_status"), dict) else {}
    coverage_pct = float(signal_context.get("coverage_pct", 0.0) or 0.0)
    quote_count = int(signal_context.get("quote_count", 0) or 0)
    failed_count = int(signal_context.get("failed_count", 0) or 0)
    if not signal.get("signal_mode") == "intraday":
        coverage_pct = float(download_status.get("coverage_pct", 0.0) or 0.0)
    return {
        "ok": True,
        "execute": False,
        "portfolio_code": None,
        "cash": None,
        "holding_count": 0,
        "quote_summary": {},
        "validation": {"ok": True, "checks": []},
        "diff_summary": {"change_count": 0, "summary_text": "Live submission blocked by data coverage guard"},
        "message": (
            block_reason
            or f"Data coverage {coverage_pct:.2f}% is below the required threshold, live rebalance blocked"
        ),
        "alert_hint": "",
        "guard_blocked": True,
        "guard_reason": (
            block_reason
            or f"数据覆盖率不足：成功 {quote_count}，失败 {failed_count}，覆盖率 {coverage_pct:.2f}%"
        ),
    }


def run_xueqiu_sync(signal: dict, execute: bool) -> dict:
    from xueqiu_adapter import sync_signal

    return sync_signal(
        signal=signal,
        config_dir=CONFIG_DIR,
        results_dir=RESULTS_DIR,
        execute=execute,
    )


# ──────────────────────────────────────────────────────────────────────────────
# 主程序
# ──────────────────────────────────────────────────────────────────────────────

def main(
    dry_run: bool = False,
    setup_mode: bool = False,
    setup_xq_mode: bool = False,
    xq_dry_run: bool = False,
    xq_sync: bool = False,
    intraday: bool = False,
    skip_refresh: bool = False,
) -> int:
    if setup_mode:
        setup_webhook()
        return 0
    if setup_xq_mode:
        setup_xueqiu()
        return 0

    print("=" * 60)
    print("  每日调仓信号生成")
    print(f"  时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * 60)

    if not skip_refresh:
        if not run_pre_signal_refresh():
            return 1
    else:
        print("\n[0/3] 跳过数据/回测刷新（由上游流程负责）")

    # 检查飞书 Webhook
    webhook_url = get_webhook_url()
    if not webhook_url:
        print("\n⚠️  还未配置飞书 Webhook！")
        print("  请运行: python step4_daily_signal.py --setup-webhook")
        print("  或者加上 --dry-run 只看信号不推送\n")

    # 导入策略引擎
    print("\n[1/3] 加载策略引擎...")
    s2 = import_strategy_engine()

    # 加载数据
    print("[2/3] 加载最新数据...")
    price_qfq, volume = load_latest_data(s2)
    if price_qfq.empty:
        print("❌ 没有数据！请先运行 step1_data_download.py")
        return 1
    print(f"  数据范围: {price_qfq.index[0].date()} ~ {price_qfq.index[-1].date()}")
    print(f"  最新交易日: {price_qfq.index[-1].date()}")

    # 生成信号
    print("[3/3] 生成调仓信号...")
    signal_context: dict[str, Any] = {}
    if intraday:
        print(f"  盘中模式: 已开启（建议执行窗口 {INTRADAY_REBALANCE_WINDOW}）")
        snapshot = fetch_intraday_snapshot(list(price_qfq.columns))
        price_qfq, volume, signal_context = apply_intraday_snapshot(price_qfq, volume, snapshot)
        print(
            f"  盘中快照覆盖: {signal_context.get('quote_count', 0)}/{len(price_qfq.columns)} "
            f"只，覆盖率 {signal_context.get('coverage_pct', 0)}%"
        )

    signal = generate_today_signal(
        s2,
        price_qfq,
        volume,
        same_day_execute=intraday,
        signal_context=signal_context,
    )
    if signal is None:
        print("❌ 无法生成信号")
        return 1

    # 打印信号
    print("\n" + "=" * 60)
    print(f"  📊 调仓信号 · {signal['exec_date']} 执行")
    print(f"  信号生成日: {signal['signal_date']}")
    print(f"  {signal['market_status']}  |  综合得分: {signal['avg_score']}")
    print(f"  今日组合收益: {signal['portfolio_daily_return']:+.4f}%")
    print("=" * 60)

    # 检查是否首次运行（没有上次持仓记录）
    if signal.get("download_status"):
        print(f"  数据下载: {signal['download_status'].get('label')}")
        print(f"  {signal['download_status'].get('detail')}")
        print("=" * 60)

    if signal.get("execution_blocked"):
        print(f"  ⚠️ 执行保护: {signal.get('execution_block_reason')}")
        print("=" * 60)

    is_first_run = not signal.get("current_weights") or all(v == 0 for v in signal.get("current_weights", {}).values())

    if is_first_run:
        print("\n📋 首次运行 - 建议建仓指令:")
        for sym, pct in sorted(signal["target_weights"].items(), key=lambda x: -x[1]):
            if pct >= 0.5:
                name = P.ETF_NAMES.get(sym, sym)
                print(f"  🟢 买入 {name}({sym}) - {pct:.0f}%")
    elif signal["changes"]:
        print("\n📋 调仓指令（与上次对比）:")
        for c in signal["changes"]:
            icon = "🔴" if c["action"] == "卖出" else "🟢"
            print(f"  {icon} {c['action']} {c['name']}({c['symbol']}) - {c['pct']}%")
    else:
        print("\n✅ 今日无需调仓，保持现有仓位")

    print("\n💰 目标持仓:")
    from step2_backtest import P
    for sym, pct in sorted(signal["target_weights"].items(), key=lambda x: -x[1]):
        if pct >= 0.5:
            print(f"  {P.ETF_NAMES.get(sym, sym)}: {pct:.0f}%")

    print("\n🏆 得分 Top 5:")
    for sym, name, score, cat in signal["top_scores"][:5]:
        print(f"  {name}: {score:.0f}")

    xq_result = None
    if xq_dry_run or xq_sync:
        effective_xq_sync = xq_sync
        if xq_sync and signal.get("execution_blocked"):
            effective_xq_sync = False
            xq_result = build_intraday_guard_result(signal)
            signal["xueqiu_sync"] = xq_result
        mode_text = "正式提交" if effective_xq_sync else "仅生成计划"
        print(f"\n🧪 雪球组合同步: {mode_text}")
        try:
            if xq_result is None:
                xq_result = run_xueqiu_sync(signal, execute=effective_xq_sync)
                signal["xueqiu_sync"] = xq_result
            quote_summary = xq_result.get("quote_summary", {}) if isinstance(xq_result, dict) else {}
            quote_daily_gain = quote_summary.get("daily_gain") if isinstance(quote_summary, dict) else None
            quote_net_value = quote_summary.get("net_value") if isinstance(quote_summary, dict) else None
            if quote_daily_gain is not None:
                signal["portfolio_daily_return"] = round(float(quote_daily_gain), 4)
                signal["portfolio_estimated_pnl"] = None
                signal["portfolio_return_source"] = "xueqiu_quote"
            if quote_net_value is not None:
                signal["xueqiu_net_value"] = float(quote_net_value)
            print(f"  {xq_result.get('message')}")
            print(f"  组合代码: {xq_result.get('portfolio_code')}")
            print(f"  持仓数量: {xq_result.get('holding_count')}")
            print(f"  现金比例: {xq_result.get('cash')}%")
            print(f"  计划文件: {xq_result.get('plan_path')}")
            if quote_daily_gain is not None:
                print(f"  Xueqiu daily gain: {float(quote_daily_gain):+.4f}%")
            if quote_net_value is not None:
                print(f"  Xueqiu net value: {float(quote_net_value):.4f}")
            if xq_result.get("auth_check"):
                print(f"  登录态检查: {xq_result['auth_check'].get('detail')}")
            if xq_result.get("validation"):
                print(f"  组合校验: {'通过' if xq_result['validation'].get('ok') else '未通过'}")
            if xq_result.get("diff_summary"):
                diff_summary = xq_result["diff_summary"]
                print(f"  仓位差异条数: {diff_summary.get('change_count', 0)}")
                print("  当前雪球组合 vs 策略目标:")
                summary_text = diff_summary.get("summary_text", "")
                if summary_text:
                    for line in str(summary_text).splitlines():
                        print(f"    {line}")
            if signal.get("portfolio_return_source") == "xueqiu_quote":
                print(f"  Final daily return in report: {signal['portfolio_daily_return']:+.4f}% (source: Xueqiu)")
            if not xq_result.get("ok", False) and xq_result.get("alert_hint"):
                print(f"  告警建议: {xq_result.get('alert_hint')}")
            if xq_sync and effective_xq_sync and not xq_result.get("ok", False):
                print("  ❌ 雪球提交失败")
        except Exception as e:
            xq_result = {"ok": False, "message": str(e)}
            signal["xueqiu_sync"] = xq_result
            print(f"  ❌ 雪球适配层执行失败: {e}")
            if xq_sync:
                return 1

    # 保存信号历史
    if signal.get("portfolio_return_source") == "xueqiu_quote":
        daily_return_path = RESULTS_DIR / "daily_portfolio_returns.csv"
        daily_return_row = pd.DataFrame([{
            "date": signal["signal_date"],
            "portfolio_daily_return": signal.get("portfolio_daily_return"),
            "portfolio_estimated_pnl": signal.get("portfolio_estimated_pnl"),
            "portfolio_return_source": signal.get("portfolio_return_source"),
            "xueqiu_net_value": signal.get("xueqiu_net_value"),
        }])
        if daily_return_path.exists():
            try:
                old_df = pd.read_csv(daily_return_path, encoding="utf-8-sig")
                daily_return_row = pd.concat([old_df, daily_return_row], ignore_index=True)
                daily_return_row = daily_return_row.drop_duplicates(subset=["date"], keep="last")
            except Exception:
                pass
        daily_return_row.to_csv(daily_return_path, index=False, encoding="utf-8-sig")

    history_path = RESULTS_DIR / "signal_history.jsonl"
    with open(history_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(signal, ensure_ascii=False) + "\n")

    # 推送飞书
    if not dry_run and webhook_url:
        print("\n📤 推送飞书...")
        card = build_signal_card(signal)
        success = send_feishu_message(webhook_url, card)
        if success:
            print("  ✅ 推送成功！")
            xq_sync_result = signal.get("xueqiu_sync", {})
            if xq_sync_result and not xq_sync_result.get("ok", False):
                alert_card = build_xueqiu_alert_card(signal)
                alert_ok = send_feishu_message(webhook_url, alert_card)
                print("  ⚠️ 已追加雪球告警消息" if alert_ok else "  ⚠️ 雪球告警消息发送失败")
        else:
            print("  ❌ 推送失败，请检查 Webhook 配置")
    elif dry_run:
        print("\n🔍 [dry-run 模式] 跳过飞书推送")
    else:
        print("\n⚠️  未配置飞书 Webhook，跳过推送")

    print("\n" + "=" * 60)
    print("  完成！")
    print("=" * 60)

    return 0


if __name__ == "__main__":
    dry_run = "--dry-run" in sys.argv
    setup_mode = "--setup-webhook" in sys.argv
    setup_xq_mode = "--setup-xq" in sys.argv
    xq_dry_run = "--xq-dry-run" in sys.argv
    xq_sync = "--xq-sync" in sys.argv
    intraday = "--intraday" in sys.argv
    skip_refresh = "--skip-refresh" in sys.argv
    sys.exit(
        main(
            dry_run=dry_run,
            setup_mode=setup_mode,
            setup_xq_mode=setup_xq_mode,
            xq_dry_run=xq_dry_run,
            xq_sync=xq_sync,
            intraday=intraday,
            skip_refresh=skip_refresh,
        )
    )
