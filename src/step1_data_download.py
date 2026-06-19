"""
量化工作流 - Step 1: 数据下载与清洗 (v3 三复权)
=================================================
核心突破:
  直接调用东财HTTP API (push2his.eastmoney.com)
  绕过akshare的fund_etf_hist_em接口
  通过显式代理 + 连接池复用 解决 RemoteDisconnected

数据三轨:
  - qfq: 东财前复权 (fqt=1) => 用于动量计算、信号生成、每日持仓市值
  - bfq: 东财不复权 (fqt=0) => 参考用（不复权真实价格）
  - hfq: 东财后复权 (fqt=2) => 用于显示真实累计收益/涨幅

注意:
  - 回测引擎 step2 用 qfq 计算持仓市值（解决份额拆分/合并导致的跳变）
  - 仪表盘 step3 用 hfq 显示各ETF真实累计收益K线
  - 交易执行时按 qfq 比例计算（等同于连续复利收益法）

运行:
  conda activate AI算法
  python step1_data_download.py            # 常规下载(缓存已有则跳过)
  python step1_data_download.py --force    # 强制重新下载全部
  python step1_data_download.py --check    # 只检查数据质量
"""

import os
import sys
import time
import logging
import argparse
import warnings
from datetime import datetime, timedelta, time as dt_time

import pandas as pd
import numpy as np
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

warnings.filterwarnings("ignore")
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

# ─── 日志 ────────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler("step1_download.log", encoding="utf-8", mode="w"),
    ],
)
log = logging.getLogger(__name__)

# ─── 目录 ────────────────────────────────────────────────────────────────────
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR  = os.path.dirname(SCRIPT_DIR) if os.path.basename(SCRIPT_DIR) == "src" else SCRIPT_DIR
CACHE_DIR = os.path.join(BASE_DIR, "cache")
QFQ_DIR   = os.path.join(CACHE_DIR, "qfq")
BFQ_DIR   = os.path.join(CACHE_DIR, "bfq")
HFQ_DIR   = os.path.join(CACHE_DIR, "hfq")
META_DIR  = os.path.join(CACHE_DIR, "meta")
RESULTS_DIR = os.path.join(BASE_DIR, "results")
for d in [CACHE_DIR, QFQ_DIR, BFQ_DIR, HFQ_DIR, META_DIR, RESULTS_DIR]:
    os.makedirs(d, exist_ok=True)

# ─── ETF 投资池（扩充版 v2）──────────────────────────────────────────────────
# (代码, 东财secid, 交易所前缀, 名称, 分类)
# 分类: attack=进攻, defense=防守, commodity=商品, overseas=海外
ETF_POOL = [
    # === A股 宽基指数 ===
    ("510330", "1.510330", "sh", "沪深300ETF",     "attack"),
    ("510500", "1.510500", "sh", "中证500ETF",     "attack"),
    ("159845", "0.159845", "sz", "中证1000ETF",    "attack"),
    ("588000", "1.588000", "sh", "科创50ETF",      "attack"),
    ("159915", "0.159915", "sz", "创业板ETF",      "attack"),
    ("159949", "0.159949", "sz", "创业板50ETF",    "attack"),
    ("588080", "1.588080", "sh", "科创芯片ETF",    "attack"),
    # === A股 行业/主题 ===
    ("159562", "0.159562", "sz", "黄金股ETF",      "attack"),
    ("159309", "0.159309", "sz", "油气ETF",        "attack"),
    ("512660", "1.512660", "sh", "军工ETF",        "attack"),
    ("159992", "0.159992", "sz", "创新药ETF",      "attack"),
    ("159825", "0.159825", "sz", "农业ETF",        "attack"),
    ("515790", "1.515790", "sh", "光伏ETF",        "attack"),
    ("516160", "1.516160", "sh", "新能源车ETF",    "attack"),
    ("159755", "0.159755", "sz", "电池ETF",        "attack"),
    ("516020", "1.516020", "sh", "化工ETF",        "attack"),
    ("515220", "1.515220", "sh", "煤炭ETF",        "attack"),
    ("512800", "1.512800", "sh", "银行ETF",        "attack"),
    ("515880", "1.515880", "sh", "通信ETF",        "attack"),
    ("512400", "1.512400", "sh", "有色ETF",        "attack"),
    ("515210", "1.515210", "sh", "钢铁ETF",        "attack"),
    ("512480", "1.512480", "sh", "半导体ETF",      "attack"),
    ("159869", "0.159869", "sz", "游戏ETF",        "attack"),
    ("512000", "1.512000", "sh", "券商ETF",        "attack"),
    ("159934", "0.159934", "sz", "黄金ETF",        "attack"),
    ("510880", "1.510880", "sh", "红利ETF",        "attack"),
    # === 海外 ===
    ("513650", "1.513650", "sh", "标普500ETF",     "overseas"),
    ("513300", "1.513300", "sh", "纳斯达克ETF",    "overseas"),
    ("513100", "1.513100", "sh", "纳指100ETF",     "overseas"),
    ("159511", "0.159511", "sz", "恒生科技ETF",    "overseas"),
    ("513060", "1.513060", "sh", "恒生医疗ETF",    "overseas"),
    ("164824", "0.164824", "sz", "印度基金LOF",    "overseas"),
    ("513030", "1.513030", "sh", "德国ETF",        "overseas"),
    ("513080", "1.513080", "sh", "法国ETF",        "overseas"),
    ("513880", "1.513880", "sh", "日经225ETF",     "overseas"),
    ("513310", "1.513310", "sh", "中韩半导体ETF",  "satellite"),
    ("520830", "1.520830", "sh", "沙特ETF",        "satellite"),
    ("159227", "0.159227", "sz", "航空航天ETF",    "satellite"),
    # === 商品 ===
    ("518880", "1.518880", "sh", "黄金ETF",              "commodity"),
    ("159980", "0.159980", "sz", "大成有色金属期货ETF",  "commodity"),
    ("161129", "0.161129", "sz", "原油LOF",              "commodity"),
    ("159981", "0.159981", "sz", "能源化工ETF",          "commodity"),
    ("159985", "0.159985", "sz", "豆粕ETF",              "commodity"),
    # === 防守（货币/债券）===
    ("511260", "1.511260", "sh", "十年国债ETF",    "defense"),
    ("511880", "1.511880", "sh", "银华日利",       "cash"),
]

START_DATE = "20180101"
END_DATE   = ""  # 动态设置为今天
MARKET_DATA_FINALIZE_TIME = dt_time(15, 10)

# ─── 东财API配置 ────────────────────────────────────────────────────────────
EM_KLINE_URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
EM_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Referer": "https://quote.eastmoney.com/",
    "Accept": "*/*",
}
EM_HTTP_RETRY_TOTAL = 1
EM_FETCH_ATTEMPTS = 2
EM_REQUEST_TIMEOUT = 12
EM_RETRY_SLEEP_BASE = 1.5
EM_QUOTE_URL = "https://push2.eastmoney.com/api/qt/stock/get"
EM_QUOTE_FIELDS = "f43,f44,f45,f46,f47,f48,f57,f58,f60"
EM_BATCH_QUOTE_URL = "https://push2.eastmoney.com/api/qt/ulist.np/get"
EM_BATCH_QUOTE_FIELDS = "f12,f14,f2,f15,f16,f17,f18,f5,f6"
QUOTE_SUPPLEMENT_MAX_CALENDAR_GAP_DAYS = 4


# ─── 自动检测代理 ───────────────────────────────────────────────────────────
def detect_proxy() -> str | None:
    try:
        import urllib.request
        proxies = urllib.request.getproxies()
        return proxies.get("https") or proxies.get("http")
    except Exception:
        return None


# ─── 创建HTTP会话 ────────────────────────────────────────────────────────────
def create_session(proxy: str | None = None) -> requests.Session:
    session = requests.Session()
    session.headers.update(EM_HEADERS)

    retry = Retry(
        total=EM_HTTP_RETRY_TOTAL,
        connect=EM_HTTP_RETRY_TOTAL,
        read=EM_HTTP_RETRY_TOTAL,
        backoff_factor=0.5,
        status_forcelist=[500, 502, 503, 504],
        allowed_methods=["GET", "HEAD"],
    )
    adapter = HTTPAdapter(
        max_retries=retry,
        pool_connections=8,
        pool_maxsize=8,
        pool_block=False,
    )
    session.mount("https://", adapter)
    session.mount("http://", adapter)

    if proxy:
        log.info(f"使用代理: {proxy}")
        session.proxies = {"http": proxy, "https": proxy}

    return session


# ─── 东财K线数据获取 ─────────────────────────────────────────────────────────
def fetch_em_kline(session: requests.Session, secid: str,
                   fqt: str = "1") -> pd.DataFrame | None:
    params = {
        "fields1": "f1,f2,f3,f4,f5,f6,f7,f8,f9,f10,f11,f12,f13",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
        "ut": "fa5fd1943c7b386f172d6893dbbd1d0c",
        "klt": "101",
        "fqt": fqt,
        "secid": secid,
        "beg": START_DATE,
        "end": END_DATE,
    }

    for attempt in range(1, EM_FETCH_ATTEMPTS + 1):
        try:
            r = session.get(EM_KLINE_URL, params=params, timeout=EM_REQUEST_TIMEOUT)
            r.raise_for_status()
            data = r.json()

            klines = data.get("data", {}).get("klines", [])
            if not klines:
                log.warning(f"[{secid}] fqt={fqt} 返回空数据 (attempt {attempt})")
                time.sleep(EM_RETRY_SLEEP_BASE)
                continue

            rows = []
            for line in klines:
                parts = line.split(",")
                if len(parts) >= 7:
                    rows.append({
                        "date":    parts[0],
                        "open":    float(parts[1]),
                        "close":   float(parts[2]),
                        "high":    float(parts[3]),
                        "low":     float(parts[4]),
                        "volume":  int(parts[5]) if parts[5] else 0,
                        "amount":  float(parts[6]) if parts[6] else 0.0,
                    })

            df = pd.DataFrame(rows)
            df["date"] = pd.to_datetime(df["date"])
            df = df.drop_duplicates(subset="date").sort_values("date").reset_index(drop=True)
            return df

        except Exception as e:
            err = str(e).split("]")[-1].strip()[:60] if "]" in str(e) else str(e)[:60]
            log.warning(f"[{secid}] fqt={fqt} attempt {attempt}: {err}")
            time.sleep(EM_RETRY_SLEEP_BASE * attempt)

    return None


# ─── 新浪备用接口 ───────────────────────────────────────────────────────────
def fetch_sina(code: str, prefix: str, max_retry: int = 3) -> pd.DataFrame | None:
    try:
        import akshare as ak
    except ImportError:
        log.error("akshare 未安装，新浪备用不可用")
        return None

    for attempt in range(1, max_retry + 1):
        try:
            df = ak.fund_etf_hist_sina(symbol=f"{prefix}{code}")
            if df is None or len(df) == 0:
                time.sleep(2)
                continue
            df["date"] = pd.to_datetime(df["date"])
            df = df.sort_values("date").reset_index(drop=True)
            df = df[(df["date"] >= START_DATE) & (df["date"] <= END_DATE)].copy()
            rename = {"vol": "volume"}
            df.rename(columns=rename, inplace=True)
            keep = [c for c in ["date", "open", "high", "low", "close", "volume", "amount"]
                    if c in df.columns]
            return df[keep]
        except Exception as e:
            log.warning(f"[{code}] 新浪 attempt {attempt}: {e}")
            time.sleep(attempt * 3)
    return None


def decode_em_quote_price(value) -> float | None:
    try:
        raw = float(value)
    except (TypeError, ValueError):
        return None
    if raw <= 0:
        return None
    return round(raw / 1000.0, 6)


def decode_em_batch_quote_price(value) -> float | None:
    try:
        raw = float(value)
    except (TypeError, ValueError):
        return None
    if raw <= 0:
        return None
    return round(raw / 1000.0, 6)


def fetch_em_batch_quote_snapshots(session: requests.Session, secids: list[str]) -> dict[str, dict]:
    if not secids:
        return {}

    quotes: dict[str, dict] = {}
    batch_size = 40
    for start in range(0, len(secids), batch_size):
        batch = secids[start:start + batch_size]
        for attempt in range(1, 5):
            try:
                active_session = session if attempt == 1 else create_session()
                resp = active_session.get(
                    EM_BATCH_QUOTE_URL,
                    params={"secids": ",".join(batch), "fields": EM_BATCH_QUOTE_FIELDS},
                    timeout=EM_REQUEST_TIMEOUT,
                )
                resp.raise_for_status()
                payload = resp.json()
                rows = payload.get("data", {}).get("diff", []) if isinstance(payload, dict) else []
                for row in rows:
                    code = str(row.get("f12", "")).zfill(6)
                    close_px = decode_em_batch_quote_price(row.get("f2"))
                    if not code or close_px is None:
                        continue
                    quotes[code] = {
                        "open": decode_em_batch_quote_price(row.get("f17")) or close_px,
                        "close": close_px,
                        "high": decode_em_batch_quote_price(row.get("f15")) or close_px,
                        "low": decode_em_batch_quote_price(row.get("f16")) or close_px,
                        "prev_close": decode_em_batch_quote_price(row.get("f18")),
                        "volume": float(row.get("f5") or 0.0),
                        "amount": float(row.get("f6") or 0.0),
                        "source": "东财批量实时行情",
                    }
                break
            except Exception as e:
                log.warning(f"批量实时行情补齐失败({len(batch)}只, attempt {attempt}): {e}")
                time.sleep(1.5 * attempt)

    return quotes


def fetch_em_quote_snapshot(session: requests.Session, secid: str) -> dict | None:
    try:
        resp = session.get(
            EM_QUOTE_URL,
            params={"secid": secid, "fields": EM_QUOTE_FIELDS},
            timeout=EM_REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
        payload = resp.json()
        data = payload.get("data", {}) if isinstance(payload, dict) else {}
        close_px = decode_em_quote_price(data.get("f43"))
        if close_px is None:
            return None
        return {
            "open": decode_em_quote_price(data.get("f46")) or close_px,
            "close": close_px,
            "high": decode_em_quote_price(data.get("f44")) or close_px,
            "low": decode_em_quote_price(data.get("f45")) or close_px,
            "volume": float(data.get("f47") or 0.0),
            "amount": float(data.get("f48") or 0.0),
            "prev_close": decode_em_quote_price(data.get("f60")),
        }
    except Exception as e:
        log.warning(f"[{secid}] 实时行情补齐失败: {e}")
        return None


def append_quote_daily_row(
    df_qfq: pd.DataFrame,
    df_bfq: pd.DataFrame,
    df_hfq: pd.DataFrame | None,
    quote: dict,
    expected_latest_day: pd.Timestamp,
    code: str,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame | None, bool]:
    if df_qfq is None or df_qfq.empty or df_bfq is None or df_bfq.empty:
        return df_qfq, df_bfq, df_hfq, False

    expected_dt = pd.Timestamp(expected_latest_day).normalize()
    qfq_last = pd.Timestamp(df_qfq["date"].max()).normalize()
    bfq_last = pd.Timestamp(df_bfq["date"].max()).normalize()
    last_dt = min(qfq_last, bfq_last)

    if last_dt >= expected_dt:
        return df_qfq, df_bfq, df_hfq, False

    calendar_gap = (expected_dt - last_dt).days
    if calendar_gap > QUOTE_SUPPLEMENT_MAX_CALENDAR_GAP_DAYS:
        log.warning(
            f"[{code}] 历史数据缺口 {calendar_gap} 天，超过实时行情单日补齐上限，跳过补齐"
        )
        return df_qfq, df_bfq, df_hfq, False

    close_px = float(quote.get("close", 0.0) or 0.0)
    if close_px <= 0:
        return df_qfq, df_bfq, df_hfq, False

    last_bfq_close = float(df_bfq["close"].iloc[-1])
    last_qfq_close = float(df_qfq["close"].iloc[-1])
    if last_bfq_close <= 0 or last_qfq_close <= 0:
        return df_qfq, df_bfq, df_hfq, False

    qfq_ratio = last_qfq_close / last_bfq_close
    bfq_row = {
        "date": expected_dt,
        "open": float(quote.get("open") or close_px),
        "close": close_px,
        "high": float(quote.get("high") or close_px),
        "low": float(quote.get("low") or close_px),
        "volume": float(quote.get("volume") or 0.0),
        "amount": float(quote.get("amount") or 0.0),
    }
    qfq_row = bfq_row.copy()
    for col in ["open", "high", "low", "close"]:
        qfq_row[col] = round(float(bfq_row[col]) * qfq_ratio, 4)

    df_bfq = df_bfq[df_bfq["date"] != expected_dt].copy()
    df_qfq = df_qfq[df_qfq["date"] != expected_dt].copy()
    df_bfq = pd.concat([df_bfq, pd.DataFrame([bfq_row])], ignore_index=True)
    df_qfq = pd.concat([df_qfq, pd.DataFrame([qfq_row])], ignore_index=True)

    if df_hfq is not None and not df_hfq.empty:
        hfq_last_close = float(df_hfq["close"].iloc[-1])
        hfq_ratio = hfq_last_close / last_bfq_close if last_bfq_close > 0 else qfq_ratio
        hfq_row = bfq_row.copy()
        for col in ["open", "high", "low", "close"]:
            hfq_row[col] = round(float(bfq_row[col]) * hfq_ratio, 4)
        df_hfq = df_hfq[df_hfq["date"] != expected_dt].copy()
        df_hfq = pd.concat([df_hfq, pd.DataFrame([hfq_row])], ignore_index=True)

    log.info(
        f"[{code}] 使用东财实时行情补齐 {expected_dt.date()} 日线 "
        f"(bfq close={close_px:.4f}, qfq ratio={qfq_ratio:.6f})"
    )
    return df_qfq, df_bfq, df_hfq, True


def find_codes_needing_quote_supplement(expected_latest_day: pd.Timestamp) -> list[str]:
    needs = []
    expected_dt = pd.Timestamp(expected_latest_day).normalize()
    for code, *_ in ETF_POOL:
        path = os.path.join(QFQ_DIR, f"{code}.csv")
        if not os.path.exists(path):
            continue
        try:
            df = pd.read_csv(path, usecols=["date"], parse_dates=["date"])
            if df.empty:
                continue
            last_dt = pd.Timestamp(df["date"].max()).normalize()
            gap_days = (expected_dt - last_dt).days
            if 0 < gap_days <= QUOTE_SUPPLEMENT_MAX_CALENDAR_GAP_DAYS:
                needs.append(code)
        except Exception:
            continue
    return needs


def supplement_cached_etf_from_quote(code: str, quote: dict, expected_latest_day: pd.Timestamp) -> bool:
    qfq_path = os.path.join(QFQ_DIR, f"{code}.csv")
    bfq_path = os.path.join(BFQ_DIR, f"{code}.csv")
    hfq_path = os.path.join(HFQ_DIR, f"{code}.csv")
    if not (os.path.exists(qfq_path) and os.path.exists(bfq_path)):
        return False

    try:
        df_qfq = pd.read_csv(qfq_path, parse_dates=["date"])
        df_bfq = pd.read_csv(bfq_path, parse_dates=["date"])
        df_hfq = pd.read_csv(hfq_path, parse_dates=["date"]) if os.path.exists(hfq_path) else None
        df_qfq, df_bfq, df_hfq, supplemented = append_quote_daily_row(
            df_qfq=df_qfq,
            df_bfq=df_bfq,
            df_hfq=df_hfq,
            quote=quote,
            expected_latest_day=expected_latest_day,
            code=code,
        )
        if not supplemented:
            return False

        clean_df(df_qfq, code).to_csv(qfq_path, index=False, encoding="utf-8-sig")
        clean_df(df_bfq, code).to_csv(bfq_path, index=False, encoding="utf-8-sig")
        if df_hfq is not None:
            clean_df(df_hfq, code).to_csv(hfq_path, index=False, encoding="utf-8-sig")
        return True
    except Exception as e:
        log.warning(f"[{code}] 缓存快速实时行情补齐失败: {e}")
        return False


# ─── 数据清洗 ────────────────────────────────────────────────────────────────
def clean_df(df: pd.DataFrame, code: str) -> pd.DataFrame:
    df = df.drop_duplicates(subset="date").sort_values("date").reset_index(drop=True)
    df = df[df["close"] > 0].copy()
    return df


def get_latest_complete_trading_day(now: datetime | None = None) -> pd.Timestamp:
    now = now or datetime.now()
    candidate = now.date()
    if now.time() < MARKET_DATA_FINALIZE_TIME:
        candidate -= timedelta(days=1)
    while candidate.weekday() >= 5:
        candidate -= timedelta(days=1)
    return pd.Timestamp(candidate)


def cache_has_intraday_latest_row(path: str, last_date: pd.Timestamp, now: datetime | None = None) -> bool:
    now = now or datetime.now()
    try:
        modified_at = datetime.fromtimestamp(os.path.getmtime(path))
    except OSError:
        return False

    last_day = pd.Timestamp(last_date).normalize()
    modified_day = pd.Timestamp(modified_at.date())
    return last_day == modified_day and modified_at.time() < MARKET_DATA_FINALIZE_TIME


def trim_to_complete_daily_rows(df: pd.DataFrame, code: str, series_name: str,
                                now: datetime | None = None) -> pd.DataFrame:
    if df is None or df.empty:
        return df

    max_complete_day = get_latest_complete_trading_day(now)
    trimmed = df[df["date"] <= max_complete_day].copy()
    dropped = len(df) - len(trimmed)
    if dropped > 0:
        log.info(
            f"[{code}] {series_name} 去掉未收盘或未确认的当日数据 {dropped} 行，仅保留至 {max_complete_day.date()}"
        )
    return trimmed


# ─── 主下载函数 ──────────────────────────────────────────────────────────────
def download_etf(session, code, secid, prefix, name, category, force=False, quote_snapshots: dict | None = None):
    qfq_path = os.path.join(QFQ_DIR, f"{code}.csv")
    bfq_path = os.path.join(BFQ_DIR, f"{code}.csv")
    hfq_path = os.path.join(HFQ_DIR, f"{code}.csv")
    now = datetime.now()
    expected_latest_day = get_latest_complete_trading_day(now)

    # 检查缓存：只有在“最后一日是已完成交易日，且不是收盘前写入的半日数据”时才跳过
    if not force and os.path.exists(qfq_path) and os.path.exists(bfq_path) and os.path.exists(hfq_path):
        try:
            df_check = pd.read_csv(qfq_path, usecols=["date"], parse_dates=["date"])
            last_date = pd.Timestamp(df_check["date"].max()).normalize()
            if cache_has_intraday_latest_row(qfq_path, last_date, now):
                log.info(
                    f"[{code}] {name} [{category}] 检测到 {last_date.date()} 是收盘前写入的数据，强制刷新"
                )
            elif last_date >= expected_latest_day:
                n = len(df_check)
                log.info(
                    f"[{code}] {name} [{category}] 跳过(已缓存至 {last_date.date()}，满足最新完整交易日 {expected_latest_day.date()}，{n} 行)"
                )
                return {"code": code, "status": "cached", "rows": n}
            else:
                log.info(
                    f"[{code}] {name} [{category}] 数据截至 {last_date.date()}，需更新至最新完整交易日 {expected_latest_day.date()}"
                )
        except Exception:
            pass

    # === 东财主接口: qfq + bfq + hfq ===
    df_qfq = fetch_em_kline(session, secid, fqt="1")
    time.sleep(0.3)
    df_bfq = fetch_em_kline(session, secid, fqt="0")
    df_hfq = None
    if df_qfq is not None and df_bfq is not None:
        time.sleep(0.3)
        df_hfq = fetch_em_kline(session, secid, fqt="2")
        time.sleep(0.3)
    else:
        log.warning(f"[{code}] {name} [{category}] qfq/bfq 未完整返回，跳过 hfq 请求并切备用源")

    source = "东财HTTP直连"
    if df_qfq is not None and df_bfq is not None and df_hfq is not None:
        log.info(f"[{code}] {name} [{category}] 东财接口成功(三复权)")
    elif df_qfq is not None and df_bfq is not None:
        common_idx = pd.Index(df_qfq["date"]).intersection(pd.Index(df_bfq["date"]))
        if len(common_idx) > 0:
            ratio = df_qfq.set_index("date").loc[common_idx, "close"].values / \
                    df_bfq.set_index("date").loc[common_idx, "close"].values
            ratio_series = pd.Series(ratio, index=common_idx)
            latest_ratio = ratio_series.iloc[-1]
            df_hfq = df_bfq.copy()
            for col in ["open", "high", "low", "close"]:
                if col in df_hfq.columns:
                    df_hfq[col] = (df_hfq[col] * latest_ratio).round(4)
            log.info(f"[{code}] {name} [{category}] qfq+bfq 成功, hfq 从比例推导(比率={latest_ratio:.4f})")
    else:
        log.warning(f"[{code}] {name} [{category}] 东财失败，切换新浪备用...")
        df_sina = fetch_sina(code, prefix)
        if df_sina is None:
            log.error(f"[{code}] {name} [{category}] 所有接口均失败")
            return {"code": code, "status": "failed", "rows": 0}

        df_bfq = df_sina.copy()
        ret = df_bfq["close"].pct_change().values.copy()
        n = len(df_bfq)
        qfq_close = np.zeros(n)
        qfq_close[-1] = float(df_bfq["close"].iloc[-1])
        for i in range(n - 2, -1, -1):
            r = ret[i + 1]
            qfq_close[i] = (qfq_close[i+1] / (1+r)
                            if (not np.isnan(r) and r > -1)
                            else qfq_close[i+1])
        scale = qfq_close / df_bfq["close"].values
        df_qfq = df_bfq.copy()
        for col in ["open", "high", "low", "close"]:
            if col in df_qfq.columns:
                df_qfq[col] = (df_qfq[col] * scale).round(4)
        df_hfq = df_bfq.copy()
        source = "新浪(备用, qfq反推, hfq=bfq)"

    # 清洗 + 对齐
    df_qfq = trim_to_complete_daily_rows(clean_df(df_qfq, code), code, "qfq", now)
    df_bfq = trim_to_complete_daily_rows(clean_df(df_bfq, code), code, "bfq", now)
    dates_common = pd.Index(df_qfq["date"]).intersection(pd.Index(df_bfq["date"]))
    df_qfq = df_qfq[df_qfq["date"].isin(dates_common)].reset_index(drop=True)
    df_bfq = df_bfq[df_bfq["date"].isin(dates_common)].reset_index(drop=True)

    if df_hfq is not None:
        df_hfq = trim_to_complete_daily_rows(clean_df(df_hfq, code), code, "hfq", now)
        dates_common2 = pd.Index(df_qfq["date"]).intersection(pd.Index(df_hfq["date"]))
        df_hfq = df_hfq[df_hfq["date"].isin(dates_common2)].reset_index(drop=True)

    quote_supplemented = False
    if not df_qfq.empty and pd.Timestamp(df_qfq["date"].max()).normalize() < expected_latest_day:
        quote = (quote_snapshots or {}).get(code)
        if quote is None:
            quote = fetch_em_quote_snapshot(session, secid)
        if quote is not None:
            df_qfq, df_bfq, df_hfq, quote_supplemented = append_quote_daily_row(
                df_qfq=df_qfq,
                df_bfq=df_bfq,
                df_hfq=df_hfq,
                quote=quote,
                expected_latest_day=expected_latest_day,
                code=code,
            )
            df_qfq = clean_df(df_qfq, code)
            df_bfq = clean_df(df_bfq, code)
            if df_hfq is not None:
                df_hfq = clean_df(df_hfq, code)

    df_qfq.to_csv(qfq_path, index=False, encoding="utf-8-sig")
    df_bfq.to_csv(bfq_path, index=False, encoding="utf-8-sig")
    if df_hfq is not None:
        df_hfq.to_csv(hfq_path, index=False, encoding="utf-8-sig")

    hfq_info = f"+hfq {len(df_hfq)}行" if df_hfq is not None else "(无hfq)"
    supplement_info = "+实时补齐" if quote_supplemented else ""
    log.info(f"[{code}] {name} [{category}] [{source}] qfq/bfq {len(df_qfq)}行 {hfq_info} "
             f"({df_qfq['date'].min().date()}~{df_qfq['date'].max().date()}){supplement_info}")
    return {
        "code": code,
        "status": "success",
        "rows": len(df_qfq),
        "source": source,
        "quote_supplemented": quote_supplemented,
    }


# ─── 交易日历 + 元信息 ───────────────────────────────────────────────────────
def fetch_exchange_scale_snapshot() -> dict:
    try:
        import akshare as ak
    except ImportError:
        log.warning("akshare 未安装，跳过基金规模快照")
        return {}

    snapshots = {}
    today = datetime.now().strftime("%Y%m%d")

    try:
        sse = ak.fund_etf_scale_sse(date=today)
        if sse is not None and not sse.empty:
            for _, row in sse.iterrows():
                code = str(row["基金代码"]).zfill(6)
                snapshots[code] = {
                    "fund_shares": float(row["基金份额"]),
                    "scale_date": str(row["统计日期"]),
                    "scale_source": "sse",
                    "nav_for_aum": np.nan,
                }
    except Exception as e:
        log.warning("获取上交所 ETF 规模失败: %s", e)

    try:
        szse = ak.fund_etf_scale_szse()
        if szse is not None and not szse.empty:
            for _, row in szse.iterrows():
                code = str(row["基金代码"]).zfill(6)
                snapshots[code] = {
                    "fund_shares": float(row["基金份额"]),
                    "scale_date": today,
                    "scale_source": "szse",
                    "nav_for_aum": float(row["净值"]) if pd.notna(row.get("净值")) else np.nan,
                }
    except Exception as e:
        log.warning("获取深交所 ETF 规模失败: %s", e)

    return snapshots


def build_calendar_and_meta():
    cal_path = os.path.join(META_DIR, "trading_calendar.csv")
    ref = os.path.join(QFQ_DIR, "510330.csv")
    if os.path.exists(ref):
        df = pd.read_csv(ref, parse_dates=["date"])
        df[["date"]].to_csv(cal_path, index=False, encoding="utf-8-sig")
        log.info(f"交易日历: {len(df)} 天")

    scale_snapshot = fetch_exchange_scale_snapshot()
    meta = []
    for item in ETF_POOL:
        code, secid, prefix, name, category = item
        p = os.path.join(QFQ_DIR, f"{code}.csv")
        if os.path.exists(p):
            try:
                df = pd.read_csv(p, parse_dates=["date"])
                amount_series = pd.to_numeric(df.get("amount"), errors="coerce")
                avg_amount_20d = float(amount_series.tail(20).mean()) if amount_series is not None and not amount_series.empty else np.nan
                last_close = float(df["close"].iloc[-1]) if not df.empty else np.nan
                scale_info = scale_snapshot.get(code, {})
                fund_shares = float(scale_info.get("fund_shares", np.nan))
                nav_for_aum = float(scale_info.get("nav_for_aum", np.nan))
                aum_price = nav_for_aum if pd.notna(nav_for_aum) else last_close
                est_aum_100m = np.nan
                if pd.notna(fund_shares) and pd.notna(aum_price):
                    est_aum_100m = fund_shares * aum_price / 1e8
                meta.append({
                    "code": code, "name": name, "secid": secid,
                    "category": category,
                    "first_date": str(df["date"].min().date()),
                    "last_date": str(df["date"].max().date()),
                    "rows": len(df),
                    "avg_amount_20d": round(avg_amount_20d, 2) if pd.notna(avg_amount_20d) else np.nan,
                    "last_close": round(last_close, 6) if pd.notna(last_close) else np.nan,
                    "fund_shares": round(fund_shares, 2) if pd.notna(fund_shares) else np.nan,
                    "est_aum_100m": round(est_aum_100m, 2) if pd.notna(est_aum_100m) else np.nan,
                    "scale_date": scale_info.get("scale_date"),
                    "scale_source": scale_info.get("scale_source"),
                })
            except Exception:
                pass
    if meta:
        pd.DataFrame(meta).to_csv(os.path.join(META_DIR, "etf_meta.csv"),
                                   index=False, encoding="utf-8-sig")


def collect_data_coverage():
    latest_dates = {}
    missing_codes = []
    expected_latest_day = get_latest_complete_trading_day()

    for code, *_ in ETF_POOL:
        path = os.path.join(QFQ_DIR, f"{code}.csv")
        if not os.path.exists(path):
            missing_codes.append(code)
            continue
        try:
            df = pd.read_csv(path, usecols=["date"], parse_dates=["date"])
            if df.empty:
                missing_codes.append(code)
                continue
            latest_dates[code] = df["date"].max()
        except Exception:
            missing_codes.append(code)

    reference_code = "510330" if "510330" in latest_dates else None
    if reference_code is None and latest_dates:
        reference_code = max(latest_dates, key=latest_dates.get)
    reference_date = latest_dates.get(reference_code) if reference_code else None

    stale_codes = []
    if reference_date is not None:
        ref_dt = pd.Timestamp(reference_date).normalize()
        for code, last_date in latest_dates.items():
            if pd.Timestamp(last_date).normalize() < ref_dt:
                stale_codes.append(code)

    expected_dt = pd.Timestamp(expected_latest_day).normalize()
    fresh_codes = []
    stale_to_expected_codes = []
    for code, last_date in latest_dates.items():
        if pd.Timestamp(last_date).normalize() >= expected_dt:
            fresh_codes.append(code)
        else:
            stale_to_expected_codes.append(code)

    latest_date_distribution = {}
    for last_date in latest_dates.values():
        date_key = pd.Timestamp(last_date).strftime("%Y-%m-%d")
        latest_date_distribution[date_key] = latest_date_distribution.get(date_key, 0) + 1

    live_pool_size = max(len(ETF_POOL) - len(missing_codes), 1)
    fresh_coverage_pct = len(fresh_codes) / live_pool_size * 100.0

    return {
        "expected_latest_date": expected_latest_day.strftime("%Y-%m-%d"),
        "reference_code": reference_code,
        "reference_latest_date": reference_date.strftime("%Y-%m-%d") if reference_date is not None else None,
        "latest_dates": {code: dt.strftime("%Y-%m-%d") for code, dt in latest_dates.items()},
        "updated_to_reference_count": len(latest_dates) - len(stale_codes),
        "stale_codes": sorted(stale_codes),
        "missing_codes": sorted(missing_codes),
        "fresh_count": len(fresh_codes),
        "fresh_codes": sorted(fresh_codes),
        "stale_success_count": len(stale_to_expected_codes),
        "stale_success_codes": sorted(stale_to_expected_codes),
        "fresh_coverage_pct": round(fresh_coverage_pct, 2),
        "latest_date_distribution": dict(sorted(latest_date_distribution.items())),
    }


def write_download_summary(results: dict, quality_issues=None):
    coverage = collect_data_coverage()
    quality_issues = quality_issues or []

    summary = {
        "run_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "run_date": datetime.now().strftime("%Y-%m-%d"),
        "pool_size": len(ETF_POOL),
        "success_count": len(results.get("success", [])),
        "cached_count": len(results.get("cached", [])),
        "failed_count": len(results.get("failed", [])),
        "success_codes": results.get("success", []),
        "cached_codes": results.get("cached", []),
        "failed_codes": results.get("failed", []),
        "download_source_counts": results.get("source_counts", {}),
        "download_source_by_code": results.get("source_by_code", {}),
        "quote_supplemented_count": len(results.get("quote_supplemented", [])),
        "quote_supplemented_codes": results.get("quote_supplemented", []),
        "all_download_ok": len(results.get("failed", [])) == 0,
        "quality_issue_count": len(quality_issues),
        "quality_issue_codes": [issue["code"] for issue in quality_issues],
        **coverage,
    }

    summary_path = os.path.join(RESULTS_DIR, "step1_download_summary.json")
    with open(summary_path, "w", encoding="utf-8") as f:
        import json
        json.dump(summary, f, ensure_ascii=False, indent=2)

    log.info(
        "fresh data coverage: %s/%s updated to expected latest date %s (%.2f%%); stale usable: %s",
        summary.get("fresh_count", 0),
        summary.get("pool_size", 0),
        summary.get("expected_latest_date"),
        summary.get("fresh_coverage_pct", 0.0),
        summary.get("stale_success_count", 0),
    )
    log.info("download summary saved: %s", summary_path)
    return summary_path


# ─── 数据质量报告 ───────────────────────────────────────────────────────────
def quality_report():
    print("\n" + "=" * 80)
    print("  数据质量报告")
    print("=" * 80)
    print(f"  {'代码':<8} {'名称':<14} {'分类':<10} {'行数':>5}  {'最大月收益':>10}  {'问题月份':<10}  {'状态'}")
    print(f"  " + "-" * 88)

    KNOWN_REAL = {"2024-09", "2024-10", "2022-11", "2026-01"}
    SPLIT_EVENTS = {"159845": "2022-08"}
    issues = []

    for item in ETF_POOL:
        code, secid, prefix, name, category = item
        p = os.path.join(QFQ_DIR, f"{code}.csv")
        if not os.path.exists(p):
            print(f"  {code:<8} {name:<14} {'文件缺失':^40}")
            continue
        try:
            df = pd.read_csv(p, parse_dates=["date"], index_col="date")
            monthly = df["close"].resample("ME").last().pct_change()
            mx = monthly.abs().max()
            worst = monthly.abs().idxmax()
            ws = worst.strftime("%Y-%m") if not pd.isna(mx) else "N/A"

            bp = os.path.join(BFQ_DIR, f"{code}.csv")
            source = "东财" if os.path.exists(bp) else "?"

            if mx > 0.25:
                if ws in KNOWN_REAL:
                    status = "OK(真实行情)"
                elif code in SPLIT_EVENTS and ws == SPLIT_EVENTS[code]:
                    if "东财" in source:
                        status = "[仍有问题] 需检查"
                    else:
                        status = "[需重下] 份额事件"
                    issues.append({"code": code, "name": name, "rate": float(mx), "month": ws, "status": status})
                else:
                    status = "[警告] 异常"
                    issues.append({"code": code, "name": name, "rate": float(mx), "month": ws, "status": status})
            else:
                status = "OK"

            print(f"  {code:<8} {name:<14} {category:<10} {len(df):>5}  {mx*100:>9.1f}%  "
                  f"{ws:<10}  {status}")
        except Exception as e:
            print(f"  {code:<8} {name:<14} 错误: {e}")

    print()
    if issues:
        print("  [需要处理]")
        for issue in issues:
            print(f"  * [{issue['code']}] {issue['name']}: {issue['rate']*100:.1f}% at {issue['month']} - {issue['status']}")
    else:
        print("  [OK] 所有数据通过质量检查")
    print("=" * 80)
    return issues


# ─── 主函数 ─────────────────────────────────────────────────────────────────
def main():
    global END_DATE
    END_DATE = datetime.now().strftime("%Y%m%d")  # 动态设置为今天

    parser = argparse.ArgumentParser(description="ETF数据下载 (扩充池)")
    parser.add_argument("--force", action="store_true", help="强制重下所有")
    parser.add_argument("--check", action="store_true", help="只检查质量")
    parser.add_argument("--no-proxy", action="store_true", help="禁用代理直连")
    args = parser.parse_args()

    if args.check:
        quality_report()
        return

    print("=" * 60)
    print("  量化工作流 v2 - Step 1: 数据下载 (扩充池)")
    print(f"  ETF 数量: {len(ETF_POOL)} 只")
    print(f"  时间范围: {START_DATE} ~ {END_DATE}")
    print("=" * 60)

    # 分类统计
    cats = {}
    for item in ETF_POOL:
        c = item[4]
        cats[c] = cats.get(c, 0) + 1
    print("  分类:")
    for cat_name, cat_count in cats.items():
        cn = {"attack": "进攻(A股)", "overseas": "海外", "commodity": "商品", "defense": "防守"}.get(cat_name, cat_name)
        print(f"    {cn}: {cat_count} 只")

    proxy = None
    if not args.no_proxy:
        proxy = detect_proxy()

    session = create_session(proxy)
    if proxy:
        print(f"  代理: {proxy}")
    else:
        print("  直连模式 (无代理)")

    expected_latest_day = get_latest_complete_trading_day()
    quote_needs = find_codes_needing_quote_supplement(expected_latest_day)
    quote_snapshots = {}
    if quote_needs:
        secid_by_code = {code: secid for code, secid, *_ in ETF_POOL}
        quote_snapshots = fetch_em_batch_quote_snapshots(
            session,
            [secid_by_code[code] for code in quote_needs if code in secid_by_code],
        )
        print(
            f"  批量实时行情预取: 需要 {len(quote_needs)} 只，成功 {len(quote_snapshots)} 只"
        )

    results = {
        "success": [],
        "cached": [],
        "failed": [],
        "quote_supplemented": [],
        "source_counts": {},
        "source_by_code": {},
    }
    quick_supplemented = set()
    for code in quote_needs:
        quote = quote_snapshots.get(code)
        if quote and supplement_cached_etf_from_quote(code, quote, expected_latest_day):
            quick_supplemented.add(code)

    for item in ETF_POOL:
        code, secid, prefix, name, category = item
        if code in quick_supplemented:
            results["cached"].append(code)
            results["quote_supplemented"].append(code)
            results["source_by_code"][code] = "东财批量实时行情补齐"
            results["source_counts"]["东财批量实时行情补齐"] = (
                results["source_counts"].get("东财批量实时行情补齐", 0) + 1
            )
            log.info(f"[{code}] {name} [{category}] 已通过批量实时行情快速补齐，跳过历史下载")
            continue

        r = download_etf(
            session,
            code,
            secid,
            prefix,
            name,
            category,
            force=args.force,
            quote_snapshots=quote_snapshots,
        )
        results[r["status"]].append(code)
        source_name = str(r.get("source") or ("缓存" if r["status"] == "cached" else r["status"]))
        results["source_by_code"][code] = source_name
        results["source_counts"][source_name] = results["source_counts"].get(source_name, 0) + 1
        if r.get("quote_supplemented"):
            results["quote_supplemented"].append(code)
        time.sleep(0.3)

    print("\n" + "=" * 60)
    print(f"  成功: {len(results['success'])} 只")
    print(f"  缓存: {len(results['cached'])} 只")
    print(f"  失败: {len(results['failed'])} 只: {results['failed']}")
    print(f"  实时行情补齐: {len(results['quote_supplemented'])} 只")
    print(f"  来源统计: {results['source_counts']}")
    print("=" * 60)

    build_calendar_and_meta()
    quality_issues = quality_report()
    write_download_summary(results, quality_issues)

    print("\n[Step 1 完成] 下一步: python step2_backtest.py")


if __name__ == "__main__":
    main()
