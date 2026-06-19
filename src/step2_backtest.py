"""
=============================================================================
Step 2: 进攻型多策略融合回测引擎（v2）
=============================================================================
核心设计:
  - 每日调仓（不限频率，适合低手续费小资金）
  - 5种子策略综合打分: 动量、趋势突破、相对强度、动量加速、量价配合
  - 30只ETF投资池（A股宽基+行业+海外+商品+防守）
  - 自适应仓位管理：强信号满仓进攻，弱信号减仓防守
  - 最大回撤控制：动态止损 + 仓位缩减

运行：
  conda activate AI算法
  python step2_backtest.py        # 标准回测
  python step2_backtest.py --wfv  # 附加 Walk-Forward Validation
=============================================================================
"""
# -*- coding: utf-8 -*-
import sys, json, logging, warnings
from pathlib import Path
from typing import Any

if sys.platform == "win32":
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")

# ── 路径 ──────────────────────────────────────────────────────────────────────
SCRIPT_DIR  = Path(__file__).resolve().parent
BASE_DIR    = SCRIPT_DIR.parent if SCRIPT_DIR.name == "src" else SCRIPT_DIR
CACHE_DIR   = BASE_DIR / "cache"
QFQ_DIR     = CACHE_DIR / "qfq"
META_DIR    = CACHE_DIR / "meta"
RESULTS_DIR = BASE_DIR / "results"
RESULTS_DIR.mkdir(parents=True, exist_ok=True)
RAW_PRICE_AVAILABLE: pd.DataFrame | None = None

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(RESULTS_DIR / "backtest.log", encoding="utf-8", mode="w"),
    ],
)
logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────────────────────────
# 策略参数（进攻型）
# ──────────────────────────────────────────────────────────────────────────────
class StrategyParams:
    # 资金与费率
    INITIAL_CAPITAL: float = 200_000.0
    COMMISSION_RATE: float = 0.000085   # 双边各万分之0.85
    SLIPPAGE_RATE:   float = 0.0001     # 万分之1 滑点

    # 回测区间
    BACKTEST_START: str = "2019-01-01"
    BACKTEST_END:   str = "2026-03-25"

    # 最低上市天数（历史数据不足时自动剔除）
    MIN_HISTORY_DAYS: int = 90   # 进攻型降低门槛

    # ===== 子策略权重 =====
    STRAT_WEIGHTS: dict = {
        "momentum":        0.20,   # 多周期动量
        "trend_break":     0.25,   # 趋势突破(MACD+均线) - 提升权重
        "relative_str":    0.20,   # 相对强度(跨品种)
        "momentum_accel":  0.15,   # 动量加速(二阶导) - 降低权重
        "volume_price":    0.20,   # 量价配合
    }

    # ===== 动量参数 =====
    MOMENTUM_WINDOWS: list = [5, 10, 20, 40, 60]   # 增加40日中等周期
    MOMENTUM_WEIGHTS: list = [0.10, 0.20, 0.30, 0.20, 0.20]

    # ===== 趋势突破参数 =====
    MA_FAST: int = 10
    MA_MEDIUM: int = 20
    MA_SLOW: int = 60
    MACD_FAST: int = 12
    MACD_SLOW: int = 26
    MACD_SIGNAL: int = 9

    # ===== 相对强度参数 =====
    RS_WINDOW: int = 60    # 与全池平均对比的窗口

    # ===== 动量加速参数 =====
    ACCEL_SHORT: int = 5    # 短期动量
    ACCEL_LONG: int = 20    # 长期动量

    # ===== 量价配合参数 =====
    VOL_MA: int = 20
    VOL_RATIO_THRESHOLD: float = 1.2  # 放量阈值

    # ===== 风险调整 =====
    VOLATILITY_WINDOW: int = 20  # 短期波动率
    SCORE_SMOOTH_SPAN: int = 5
    SCORE_POWER: float = 1.35
    ABS_MOM_WINDOWS: list = [20, 60, 120]
    ABS_MOM_WEIGHTS: list = [0.25, 0.35, 0.40]
    DEFENSE_MOM_WINDOWS: list = [20, 60, 120]
    DEFENSE_MOM_WEIGHTS: list = [0.20, 0.35, 0.45]

    # ===== 仓位管理 =====
    MAX_POSITIONS: int = 3           # 进攻仓只保留最强的少数标的
    MAX_DEFENSE_POSITIONS: int = 1
    MAX_PER_CATEGORY: int = 2
    MIN_SINGLE_WEIGHT: float = 0.08  # 单只最低权重
    MAX_SINGLE_WEIGHT: float = 0.42  # 单只最高权重
    CASH_RESERVE: float = 0.03       # 降低底仓现金比例
    DEFENSE_MAX_SINGLE_WEIGHT: float = 0.65
    MAX_SATELLITE_POSITIONS: int = 1
    MAX_COMMODITY_POSITIONS: int = 1

    # ===== 基金池过滤 =====
    LIQUIDITY_LOOKBACK: int = 20
    MIN_HISTORY_BY_LAYER: dict = {
        "core": 120,
        "commodity": 120,
        "satellite": 140,
        "defense": 80,
        "cash": 60,
    }
    MIN_AVG_AMOUNT_BY_LAYER: dict = {
        "core": 20_000_000.0,
        "commodity": 15_000_000.0,
        "satellite": 10_000_000.0,
        "defense": 5_000_000.0,
        "cash": 1_000_000.0,
    }
    MIN_AUM_100M_BY_LAYER: dict = {
        "core": 5.0,
        "commodity": 3.0,
        "satellite": 2.0,
        "defense": 5.0,
        "cash": 5.0,
    }
    MISSING_AUM_AMOUNT_MULTIPLIER: float = 1.5

    # ===== 自适应仓位 =====
    # 综合得分排名决定仓位
    SCORE_THRESHOLD_FULL: float = 0.40
    SCORE_THRESHOLD_HALF: float = 0.12
    ABS_MOM_THRESHOLD: float = 0.0
    MARKET_BREADTH_FULL: float = 0.55
    MARKET_BREADTH_HALF: float = 0.35
    MARKET_BREADTH_LOW: float = 0.20
    LEADER_SCORE_FULL: float = 0.30
    LEADER_SCORE_HALF: float = 0.10
    LEADER_SCORE_LOW: float = -0.05
    # 低于-0.1空仓

    # ===== 止损控制 =====
    DRAWDOWN_SOFT_LIMIT: float = 0.25  # 25% 软止损（减仓到50%）
    DRAWDOWN_HARD_LIMIT: float = 0.30  # 30% 硬止损（清仓）

    # ===== 换手阈值 =====
    TURNOVER_THRESHOLD: float = 0.12
    REBALANCE_WEEKDAYS: tuple = (0, 2, 4)
    MIN_HOLD_DAYS: int = 5
    SWITCH_SCORE_GAP: float = 0.18
    EXIT_SCORE_GAP: float = 0.05
    MIN_REBALANCE_TURNOVER: float = 0.18
    PRACTICAL_WEIGHT_STEP: float = 0.01
    PRACTICAL_REBALANCE_TOLERANCE: float = 0.035
    PRACTICAL_MIN_WEIGHT: float = 0.005
    MAX_STALE_SIGNAL_DAYS: int = 1

    # ===== 大盘择时（用沪深300）=====
    MARKET_FILTER_SYMBOL: str = "510330"
    MARKET_MA_SHORT: int = 10
    MARKET_MA_LONG: int = 30
    CANARY_POOL: list = ["510330", "159915", "513300", "159511", "516160", "159985"]
    CANARY_MA_WINDOW: int = 200
    CANARY_SKIP_MONTH: int = 21
    CANARY_MOM_WINDOWS: list = [63, 126, 252]
    CANARY_MOM_WEIGHTS: list = [0.3, 0.3, 0.4]
    CANARY_RISK_ON_THRESHOLD: float = 0.67
    CANARY_RISK_MID_THRESHOLD: float = 0.50
    CANARY_ATTACK_CAP_MID: float = 1.00
    CANARY_ATTACK_CAP_LOW: float = 1.00
    MIN_SKIP_MOM_FILTER: float = -9.0

    # ===== v3 tactical allocator =====
    ATTACK_MA_FLOOR: float = 0.95
    ATTACK_RET20_FLOOR: float = -0.10
    ATTACK_RET60_FLOOR: float = -0.05
    ATTACK_TOP_N: int = 5
    ATTACK_AVG_N: int = 8
    ATTACK_FULL_THRESHOLD: float = 0.15
    ATTACK_HALF_THRESHOLD: float = 0.05
    ATTACK_LOW_THRESHOLD: float = -9.0
    ATTACK_FULL_RATIO: float = 1.00
    ATTACK_HALF_RATIO: float = 0.95
    ATTACK_LOW_RATIO: float = 0.70
    BEAR_ATTACK_CAP: float = 0.90
    ATTACK_TEMP: float = 1.00
    ATTACK_MAX_SINGLE: float = 0.38
    CORE_TOP_N: int = 4
    DIVIDEND_TOP_N: int = 2
    COMMODITY_TOP_N: int = 1
    SATELLITE_TOP_N: int = 1
    CORE_TARGET_SHARE: float = 0.84
    DIVIDEND_TARGET_SHARE: float = 0.12
    DIVIDEND_WEAK_TARGET_SHARE: float = 0.22
    DIVIDEND_CHOP_TARGET_SHARE: float = 0.36
    COMMODITY_TARGET_SHARE: float = 0.12
    SATELLITE_TARGET_SHARE: float = 0.06
    CORE_MIN_SCORE: float = 0.00
    DIVIDEND_MIN_SCORE: float = -0.02
    MIN_COMMODITY_SCORE: float = 0.08
    MIN_SATELLITE_SCORE: float = 0.08
    MIN_CORE_BREADTH: float = 0.05
    MIN_ATTACK_MARKET_STRENGTH: float = 0.20
    DIVIDEND_CANARY_THRESHOLD: float = 0.35
    FALLBACK_TOP_N: int = 2
    FALLBACK_TARGET_SHARE: float = 0.08
    FALLBACK_WEAK_TARGET_SHARE: float = 0.18
    FALLBACK_CHOP_TARGET_SHARE: float = 0.30
    FALLBACK_MIN_SCORE: float = -0.02
    VALUE_ATTACK_CAP: float = 1.0
    VALUE_DIVIDEND_BOOST: float = 0.0
    VALUE_FALLBACK_BOOST: float = 0.0
    WEAK_REGIME_ATTACK_CAP: float = 1.0
    WEAK_REGIME_CANARY_MAX: float = -1.0
    WEAK_REGIME_CORE_MAX: float = -1.0
    BREAKOUT_CONFIRM_WINDOW: int = 5
    BREAKOUT_MA_WINDOW: int = 20
    BREAKOUT_RET_MIN: float = 0.005
    BREAKOUT_ER_MIN: float = 0.18
    SATELLITE_CANARY_THRESHOLD: float = 0.50
    COMMODITY_BEAR_SHARE_MULTIPLIER: float = 0.50
    COMMODITY_WEAK_SHARE_MULTIPLIER: float = 0.35
    CHOP_WINDOW: int = 20
    CHOP_ER_LOW: float = 0.28
    CHOP_ER_MID: float = 0.38
    CHOP_NEUTRAL_RETURN: float = 0.03
    CHOP_ATTACK_CAP: float = 0.65
    CHOP_COMMODITY_MULTIPLIER: float = 0.60
    CHOP_TURNOVER_MULTIPLIER: float = 1.60
    CHOP_SWITCH_GAP_MULTIPLIER: float = 1.35
    DIVIDEND_CATEGORIES: tuple = ("绾㈠埄", "绾㈠埄浣庢尝")
    FALLBACK_CATEGORIES: tuple = ("煤炭", "银行", "通信", "有色", "钢铁")
    HIGH_BETA_CATEGORIES: tuple = ("成长科技", "半导体", "新能源", "军工", "创新药", "游戏", "券商")
    DEFENSE_TOP_N: int = 1
    DEFENSE_MIN_SCORE: float = -999.0
    CASH_TOP_N: int = 1
    REBALANCE_DAYS_CFG: tuple = (0, 2, 4)
    REBALANCE_MIN_HOLD_DAYS: int = 5
    EMERGENCY_ATTACK_RATIO: float = 0.10
    EMERGENCY_PREV_ATTACK: float = 0.25

    # ===== 资产分类 =====
    ATTACK_POOL: list = [
        # A股宽基
        "510330", "510500", "159845", "588000", "159915", "159949", "588080",
        # A股行业主题
        "159562", "159309", "512660", "159992", "159825", "515790", "516160",
        "512480", "159869", "512000", "159934",
        # 海外
        "513650", "513300", "513100", "159511", "513060",
        "164824", "513030", "513080", "513880", "513310", "520830",
        # 商品
        "518880", "159980", "161129", "159981", "159985",
    ]
    DEFENSE_POOL: list = ["511260"]
    CASH_POOL: list = ["511880"]

    ETF_NAMES: dict = {
        # A股宽基
        "510330": "沪深300ETF",  "510500": "中证500ETF",
        "159845": "中证1000ETF", "588000": "科创50ETF",
        "159915": "创业板ETF",   "159949": "创业板50ETF",
        "588080": "科创芯片ETF",
        # A股行业
        "159562": "黄金股ETF",   "159309": "油气ETF",
        "512660": "军工ETF",     "159992": "创新药ETF",
        "159825": "农业ETF",     "515790": "光伏ETF",
        "516160": "新能源车ETF", "512480": "半导体ETF",
        "159869": "游戏ETF",     "512000": "券商ETF",
        "159934": "黄金ETF",
        # 海外
        "513530": "港股通红利ETF","513650": "标普500ETF",
        "513300": "纳斯达克ETF",  "513100": "纳指100ETF",
        "159511": "恒生科技ETF",  "513060": "恒生医疗ETF",
        "164824": "印度基金LOF",  "513030": "德国ETF",
        "513080": "法国ETF",      "513880": "日经225ETF",
        "513310": "中韩半导体ETF","520830": "沙特ETF",
        # 商品
        "518880": "黄金ETF",     "159980": "大成有色金属期货ETF",
        "161129": "原油LOF",     "159981": "能源化工ETF",
        "159985": "豆粕ETF",
        # 防守
        "511090": "30年国债ETF", "511260": "十年国债ETF",
        "511220": "城投债ETF",   "511010": "国债ETF",
        "511880": "银华日利",    "511990": "华宝添益",
        "159001": "货币ETF",
    }

    ETF_CATEGORY: dict = {
        "510330": "A股宽基", "510500": "A股宽基", "159845": "A股宽基",
        "588000": "成长科技", "159915": "成长科技", "159949": "成长科技",
        "588080": "半导体", "159562": "黄金", "159309": "油气链",
        "512660": "军工", "159992": "创新药", "159825": "农业股",
        "515790": "新能源", "516160": "新能源", "512480": "半导体",
        "159869": "传媒游戏", "512000": "券商", "159934": "黄金",
        "513530": "港股", "513650": "美股", "513300": "美股",
        "513100": "美股", "159511": "港股", "513060": "港股",
        "164824": "印度", "513030": "欧洲", "513080": "欧洲",
        "513880": "日本", "513310": "半导体", "520830": "中东",
        "518880": "黄金", "159980": "有色商品", "161129": "油气链",
        "159981": "能化商品", "159985": "农产品商品",
        "511090": "债券", "511260": "债券", "511220": "债券", "511010": "债券",
        "511880": "现金管理", "511990": "现金管理", "159001": "现金管理",
    }

    ETF_LAYER: dict = {
        "510330": "core", "510500": "core", "159845": "core", "588000": "core",
        "159915": "core", "159949": "core", "588080": "core", "159562": "core",
        "159309": "core", "512660": "core", "159992": "core", "159825": "core",
        "515790": "core", "516160": "core", "512480": "core", "159869": "core",
        "512000": "core", "159934": "core", "513530": "core", "513650": "core",
        "513300": "core", "513100": "core", "159511": "core", "513060": "core",
        "164824": "satellite", "513030": "satellite", "513080": "satellite", "513880": "satellite",
        "513310": "satellite", "520830": "satellite",
        "518880": "commodity", "159980": "commodity", "161129": "commodity",
        "159981": "commodity", "159985": "commodity",
        "511090": "defense", "511260": "defense", "511220": "defense", "511010": "defense",
        "511880": "cash", "511990": "cash", "159001": "cash",
    }

    BUCKET_LIMITS: dict = {
        "A股宽基": 2,
        "成长科技": 2,
        "半导体": 2,
        "新能源": 2,
        "黄金": 2,
        "油气链": 2,
        "美股": 2,
        "港股": 2,
        "欧洲": 1,
        "日本": 1,
        "印度": 1,
        "中东": 1,
        "有色商品": 1,
        "能化商品": 1,
        "农产品商品": 1,
        "债券": 2,
        "现金管理": 1,
    }


P = StrategyParams()

# v3.2 pool expansion overrides
P.ATTACK_POOL = [
    "510330", "510500", "159845", "588000", "159915", "159949", "588080",
    "159562", "159309", "512660", "159992", "159825", "515790", "516160",
    "159755", "516020", "515220", "512800", "515880", "512400", "515210",
    "512480", "159869", "512000", "159934", "510880",
    "513650", "513300", "513100", "159511", "513060",
    "164824", "513030", "513080", "513880", "513310", "520830", "159227",
    "518880", "159980", "161129", "159981", "159985",
]
P.CANARY_POOL = ["510330", "159915", "513300", "159511", "516160", "159985", "510880"]
P.DEFENSE_POOL = ["511260"]
P.CASH_POOL = ["511880"]
P.MAX_DEFENSE_POSITIONS = 1
P.DEFENSE_TOP_N = 1
P.DIVIDEND_CATEGORIES = ("红利",)
P.FALLBACK_CATEGORIES = ("煤炭", "银行", "通信", "有色", "钢铁")
P.HIGH_BETA_CATEGORIES = ()
P.ETF_NAMES.update({
    "159755": "电池ETF",
    "516020": "化工ETF",
    "515220": "煤炭ETF",
    "512800": "银行ETF",
    "515880": "通信ETF",
    "512400": "有色ETF",
    "515210": "钢铁ETF",
    "510880": "红利ETF",
    "159227": "航空航天ETF",
})
P.ETF_CATEGORY.update({
    "159755": "新能源",
    "516020": "化工周期",
    "515220": "煤炭",
    "512800": "银行",
    "515880": "通信",
    "512400": "有色",
    "515210": "钢铁",
    "510880": "红利",
    "159227": "军工",
})
P.ETF_LAYER.update({
    "159755": "core",
    "516020": "core",
    "515220": "core",
    "512800": "core",
    "515880": "core",
    "512400": "core",
    "515210": "core",
    "510880": "core",
    "159227": "satellite",
})
P.CORE_TOP_N = 3
P.DIVIDEND_TOP_N = 2
P.DIVIDEND_TARGET_SHARE = 0.06
P.DIVIDEND_WEAK_TARGET_SHARE = 0.18
P.DIVIDEND_CHOP_TARGET_SHARE = 0.30
P.DIVIDEND_MIN_SCORE = -0.04
P.DIVIDEND_CANARY_THRESHOLD = 0.30
P.FALLBACK_TOP_N = 2
P.FALLBACK_TARGET_SHARE = 0.04
P.FALLBACK_WEAK_TARGET_SHARE = 0.10
P.FALLBACK_CHOP_TARGET_SHARE = 0.16
P.FALLBACK_MIN_SCORE = -0.04
P.VALUE_ATTACK_CAP = 1.0
P.VALUE_DIVIDEND_BOOST = 0.0
P.VALUE_FALLBACK_BOOST = 0.0
P.WEAK_REGIME_ATTACK_CAP = 1.0
P.WEAK_REGIME_CANARY_MAX = -1.0
P.WEAK_REGIME_CORE_MAX = -1.0
P.BREAKOUT_CONFIRM_WINDOW = 5
P.BREAKOUT_MA_WINDOW = 20
P.BREAKOUT_RET_MIN = -1.0
P.BREAKOUT_ER_MIN = -1.0
P.BUCKET_LIMITS.update({
    "化工周期": 1,
    "煤炭": 1,
    "银行": 1,
    "通信": 1,
    "有色": 1,
    "钢铁": 1,
    "红利": 1,
    "红利低波": 1,
})
P.COMMODITY_TARGET_SHARE = 0.12
P.SATELLITE_TARGET_SHARE = 0.04
P.MIN_SATELLITE_SCORE = 0.05
P.MIN_ATTACK_MARKET_STRENGTH = 0.10
P.ATTACK_FULL_THRESHOLD = 0.15
P.ATTACK_HALF_THRESHOLD = 0.00
P.BEAR_ATTACK_CAP = 0.90
P.CHOP_ATTACK_CAP = 0.72
P.CHOP_COMMODITY_MULTIPLIER = 0.75
P.CHOP_TURNOVER_MULTIPLIER = 1.55
P.CHOP_SWITCH_GAP_MULTIPLIER = 1.35
P.CHOP_ER_LOW = 0.22
P.CHOP_ER_MID = 0.38
P.CHOP_NEUTRAL_RETURN = 0.03


def rank_to_score(df: pd.DataFrame) -> pd.DataFrame:
    """Convert cross-sectional percentile rank into [-1, 1] scores."""
    ranked = df.rank(axis=1, pct=True, na_option="keep")
    return (ranked - 0.5) * 2.0


def safe_float(value, default=np.nan) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def load_filter_meta() -> pd.DataFrame:
    meta_path = META_DIR / "etf_meta.csv"
    if not meta_path.exists():
        return pd.DataFrame()

    df = pd.read_csv(meta_path, encoding="utf-8-sig")
    if "code" not in df.columns:
        return pd.DataFrame()

    df["code"] = df["code"].astype(str).str.zfill(6)
    return df.set_index("code")


def min_history_required(sym: str) -> int:
    layer = P.ETF_LAYER.get(sym, "core")
    return int(P.MIN_HISTORY_BY_LAYER.get(layer, P.MIN_HISTORY_DAYS))


def passes_asset_filters(sym: str,
                         dt: pd.Timestamp,
                         history_count: pd.DataFrame,
                         amount_ma: pd.DataFrame,
                         asset_meta: pd.DataFrame) -> bool:
    layer = P.ETF_LAYER.get(sym, "core")
    min_history = min_history_required(sym)

    if sym not in history_count.columns or safe_float(history_count.loc[dt, sym], 0.0) < min_history:
        return False

    amount_val = safe_float(amount_ma.loc[dt, sym], np.nan) if sym in amount_ma.columns else np.nan
    min_amount = float(P.MIN_AVG_AMOUNT_BY_LAYER.get(layer, P.MIN_AVG_AMOUNT_BY_LAYER["core"]))
    if np.isnan(amount_val) or amount_val < min_amount:
        return False

    if sym in asset_meta.index:
        aum_val = safe_float(asset_meta.loc[sym].get("est_aum_100m"), np.nan)
        if not np.isnan(aum_val):
            min_aum = float(P.MIN_AUM_100M_BY_LAYER.get(layer, P.MIN_AUM_100M_BY_LAYER["core"]))
            return aum_val >= min_aum

    return amount_val >= min_amount * P.MISSING_AUM_AMOUNT_MULTIPLIER


def resolve_backtest_window(price_qfq: pd.DataFrame,
                            start: str | None = None,
                            end: str | None = None) -> tuple[str, str, pd.DatetimeIndex]:
    start = start or P.BACKTEST_START
    max_price_date = str(price_qfq.index.max().date())

    if end is not None:
        resolved_end = end
    elif not P.BACKTEST_END or pd.Timestamp(P.BACKTEST_END) < pd.Timestamp(max_price_date):
        resolved_end = max_price_date
    else:
        resolved_end = P.BACKTEST_END

    if pd.Timestamp(resolved_end) > pd.Timestamp(max_price_date):
        resolved_end = max_price_date

    idx = price_qfq.loc[start:resolved_end].index
    return start, resolved_end, idx


def clip_and_normalize_weights(raw_weights: dict[str, float],
                               budget: float,
                               min_weight: float,
                               max_weight: float) -> dict[str, float]:
    """Normalize a raw weight map under simple min/max constraints."""
    if budget <= 0:
        return {k: 0.0 for k in raw_weights}

    positive = {k: max(float(v), 0.0) for k, v in raw_weights.items() if float(v) > 0}
    if not positive:
        return {k: 0.0 for k in raw_weights}

    weights = {k: v / sum(positive.values()) * budget for k, v in positive.items()}
    names = list(weights)

    if len(names) == 1:
        sym = names[0]
        return {k: (budget if k == sym else 0.0) for k in raw_weights}

    for _ in range(8):
        adjusted = False
        locked = set()

        for sym in names:
            if weights[sym] > max_weight:
                weights[sym] = max_weight
                locked.add(sym)
                adjusted = True

        if min_weight > 0 and budget >= min_weight * len(names):
            for sym in names:
                if sym not in locked and weights[sym] < min_weight:
                    weights[sym] = min_weight
                    locked.add(sym)
                    adjusted = True

        free = [sym for sym in names if sym not in locked]
        locked_total = sum(weights[sym] for sym in locked)
        remaining = max(budget - locked_total, 0.0)
        if free:
            free_raw = sum(positive[sym] for sym in free)
            if free_raw <= 0:
                equal_weight = remaining / len(free)
                for sym in free:
                    weights[sym] = equal_weight
            else:
                for sym in free:
                    weights[sym] = positive[sym] / free_raw * remaining

        if not adjusted:
            break

    total = sum(weights.values())
    if total > 0:
        weights = {k: v / total * budget for k, v in weights.items()}

    result = {k: 0.0 for k in raw_weights}
    result.update(weights)
    return result


def select_diversified_top(candidates: list[tuple[str, float]],
                           max_positions: int,
                           category_map: dict[str, str],
                           max_per_category: int,
                           layer_map: dict[str, str] | None = None,
                           bucket_limits: dict[str, int] | None = None) -> list[tuple[str, float]]:
    picked = []
    cat_counts: dict[str, int] = {}
    layer_counts: dict[str, int] = {}
    for sym, score in candidates:
        cat = category_map.get(sym, "其他")
        cat_limit = int(bucket_limits.get(cat, max_per_category)) if bucket_limits is not None else max_per_category
        if cat_counts.get(cat, 0) >= cat_limit:
            continue
        layer = layer_map.get(sym, "core") if layer_map is not None else "core"
        if layer == "satellite" and layer_counts.get(layer, 0) >= P.MAX_SATELLITE_POSITIONS:
            continue
        if layer == "commodity" and layer_counts.get(layer, 0) >= P.MAX_COMMODITY_POSITIONS:
            continue
        picked.append((sym, score))
        cat_counts[cat] = cat_counts.get(cat, 0) + 1
        layer_counts[layer] = layer_counts.get(layer, 0) + 1
        if len(picked) >= max_positions:
            break
    return picked


def symbols_in_layer(symbols: list[str], layer: str) -> list[str]:
    return [sym for sym in symbols if P.ETF_LAYER.get(sym, "core") == layer]


def symbols_in_categories(symbols: list[str], categories: tuple[str, ...]) -> list[str]:
    return [sym for sym in symbols if P.ETF_CATEGORY.get(sym, "") in categories]


def should_rebalance(prev_weights: dict[str, float],
                     proposed_weights: dict[str, float],
                     prev_scores: dict[str, float],
                     proposed_scores: dict[str, float],
                     turnover_threshold: float | None = None,
                     min_rebalance_turnover: float | None = None,
                     switch_score_gap: float | None = None,
                     exit_score_gap: float | None = None) -> tuple[bool, float]:
    turnover_threshold = P.TURNOVER_THRESHOLD if turnover_threshold is None else turnover_threshold
    min_rebalance_turnover = P.MIN_REBALANCE_TURNOVER if min_rebalance_turnover is None else min_rebalance_turnover
    switch_score_gap = P.SWITCH_SCORE_GAP if switch_score_gap is None else switch_score_gap
    exit_score_gap = P.EXIT_SCORE_GAP if exit_score_gap is None else exit_score_gap
    all_syms = set(prev_weights) | set(proposed_weights)
    turnover = sum(abs(proposed_weights.get(s, 0.0) - prev_weights.get(s, 0.0)) for s in all_syms)

    if turnover >= min_rebalance_turnover:
        return True, turnover

    prev_held = {s for s, w in prev_weights.items() if w > 1e-6}
    next_held = {s for s, w in proposed_weights.items() if w > 1e-6}
    if prev_held != next_held:
        strongest_new = max((proposed_scores.get(s, -9.0) for s in next_held - prev_held), default=-9.0)
        weakest_old = min((prev_scores.get(s, 9.0) for s in prev_held), default=9.0)
        if strongest_new - weakest_old >= switch_score_gap:
            return True, turnover

    for sym in prev_held:
        if proposed_scores.get(sym, -9.0) <= exit_score_gap and proposed_weights.get(sym, 0.0) < prev_weights.get(sym, 0.0):
            return True, turnover

    return turnover >= turnover_threshold, turnover


def quantize_weights_to_step(weights: dict[str, float],
                             total_target: float = 1.0,
                             step: float | None = None,
                             min_weight: float | None = None) -> dict[str, float]:
    step = P.PRACTICAL_WEIGHT_STEP if step is None else step
    min_weight = P.PRACTICAL_MIN_WEIGHT if min_weight is None else min_weight
    positive = {
        str(sym): max(float(weight), 0.0)
        for sym, weight in weights.items()
        if float(weight) > 0
    }
    if not positive or total_target <= 0:
        return {}

    total = sum(positive.values())
    if total <= 0:
        return {}

    total_units = int(round(total_target / step))
    rows = []
    assigned_units = 0
    for sym, weight in positive.items():
        scaled = weight / total * total_target
        raw_units = scaled / step
        floor_units = int(raw_units)
        assigned_units += floor_units
        rows.append(
            {
                "symbol": sym,
                "units": floor_units,
                "remainder": raw_units - floor_units,
                "weight": scaled,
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

    quantized = {}
    min_units = max(int(round(min_weight / step)), 1)
    for item in rows:
        if item["units"] < min_units:
            continue
        quantized[item["symbol"]] = round(item["units"] * step, 6)

    if quantized:
        total_q = sum(quantized.values())
        if abs(total_q - total_target) > 1e-9:
            quantized = {
                sym: round(weight / total_q * total_target, 6)
                for sym, weight in quantized.items()
            }
            quantized = quantize_weights_to_step(
                quantized,
                total_target=total_target,
                step=step,
                min_weight=min_weight,
            )
    return quantized


def apply_practical_weight_constraints(prev_weights: dict[str, float],
                                       proposed_weights: dict[str, float],
                                       tolerance: float | None = None,
                                       step: float | None = None,
                                       min_weight: float | None = None) -> tuple[dict[str, float], dict[str, Any]]:
    tolerance = P.PRACTICAL_REBALANCE_TOLERANCE if tolerance is None else tolerance
    step = P.PRACTICAL_WEIGHT_STEP if step is None else step
    min_weight = P.PRACTICAL_MIN_WEIGHT if min_weight is None else min_weight

    prev_quantized = quantize_weights_to_step(prev_weights, total_target=1.0, step=step, min_weight=min_weight)
    proposed_quantized = quantize_weights_to_step(proposed_weights, total_target=1.0, step=step, min_weight=min_weight)

    fixed_weights: dict[str, float] = {}
    actionable_targets: dict[str, float] = {}
    skipped_changes = []
    all_symbols = sorted(set(prev_quantized) | set(proposed_quantized))

    for sym in all_symbols:
        prev = prev_quantized.get(sym, 0.0)
        target = proposed_quantized.get(sym, 0.0)
        delta = round(target - prev, 6)
        if abs(delta) <= tolerance:
            if prev > 0:
                fixed_weights[sym] = prev
            if abs(delta) > 0:
                skipped_changes.append(
                    {
                        "symbol": sym,
                        "prev_weight": round(prev, 6),
                        "target_weight": round(target, 6),
                        "delta": delta,
                    }
                )
        else:
            if target > 0:
                actionable_targets[sym] = target

    fixed_total = round(sum(fixed_weights.values()), 6)
    remaining_total = round(max(1.0 - fixed_total, 0.0), 6)
    actionable_quantized = quantize_weights_to_step(
        actionable_targets,
        total_target=remaining_total,
        step=step,
        min_weight=min_weight,
    ) if remaining_total > 0 and actionable_targets else {}

    final_weights = fixed_weights.copy()
    for sym, weight in actionable_quantized.items():
        final_weights[sym] = round(weight, 6)

    final_total = round(sum(final_weights.values()), 6)
    if final_total > 0 and abs(final_total - 1.0) > 1e-9:
        remainder = round(max(1.0 - final_total, 0.0), 6)
        candidates = actionable_quantized or proposed_quantized or prev_quantized
        top_sym = max(candidates.items(), key=lambda item: item[1])[0] if candidates else None
        if top_sym is not None and remainder >= step - 1e-9:
            final_weights[top_sym] = round(final_weights.get(top_sym, 0.0) + remainder, 6)
            final_weights = quantize_weights_to_step(final_weights, total_target=1.0, step=step, min_weight=min_weight)

    summary = {
        "step": step,
        "tolerance": tolerance,
        "skipped_change_count": len(skipped_changes),
    }
    return final_weights, summary


# ──────────────────────────────────────────────────────────────────────────────
# 数据加载
# ──────────────────────────────────────────────────────────────────────────────

def load_price_matrix(data_dir: Path, field: str = "close") -> pd.DataFrame:
    global RAW_PRICE_AVAILABLE
    all_syms = list(P.ATTACK_POOL) + list(P.DEFENSE_POOL) + list(P.CASH_POOL)
    frames = {}
    availability = {}
    for sym in all_syms:
        path = data_dir / f"{sym}.csv"
        if path.exists():
            df = pd.read_csv(path, index_col=0, parse_dates=True, encoding="utf-8")
            df.index = pd.to_datetime(df.index)
            if field in df.columns:
                series = df[field].astype(float)
                frames[sym] = series
                availability[sym] = series.notna()
    if not frames:
        raise FileNotFoundError(f"在 {data_dir} 下未找到任何 CSV 文件，请先运行 step1_data_download.py")
    wide = pd.DataFrame(frames).sort_index()
    RAW_PRICE_AVAILABLE = pd.DataFrame(availability).reindex(wide.index).reindex(columns=wide.columns).fillna(False)
    return wide


def build_fresh_price_mask(price_qfq: pd.DataFrame) -> pd.DataFrame:
    if RAW_PRICE_AVAILABLE is None or RAW_PRICE_AVAILABLE.empty:
        return price_qfq.notna()
    available = RAW_PRICE_AVAILABLE.reindex(price_qfq.index).reindex(columns=price_qfq.columns).fillna(False)
    last_seen = pd.DataFrame(index=price_qfq.index, columns=price_qfq.columns, dtype="datetime64[ns]")
    for sym in price_qfq.columns:
        seen_dates = pd.Series(price_qfq.index.where(available[sym].to_numpy()), index=price_qfq.index)
        last_seen[sym] = pd.to_datetime(seen_dates.ffill())
    age_days = last_seen.apply(lambda col: (pd.Series(col.index, index=col.index) - col).dt.days)
    return age_days <= P.MAX_STALE_SIGNAL_DAYS


def load_volume_matrix(data_dir: Path) -> pd.DataFrame:
    """加载成交量矩阵"""
    all_syms = list(P.ATTACK_POOL) + list(P.DEFENSE_POOL) + list(P.CASH_POOL)
    frames = {}
    for sym in all_syms:
        path = data_dir / f"{sym}.csv"
        if path.exists():
            df = pd.read_csv(path, index_col=0, parse_dates=True, encoding="utf-8")
            df.index = pd.to_datetime(df.index)
            if "volume" in df.columns:
                frames[sym] = df["volume"].astype(float)
    return pd.DataFrame(frames).sort_index() if frames else pd.DataFrame()


def load_amount_matrix(data_dir: Path) -> pd.DataFrame:
    """加载成交额矩阵"""
    all_syms = list(P.ATTACK_POOL) + list(P.DEFENSE_POOL) + list(P.CASH_POOL)
    frames = {}
    for sym in all_syms:
        path = data_dir / f"{sym}.csv"
        if path.exists():
            df = pd.read_csv(path, index_col=0, parse_dates=True, encoding="utf-8")
            df.index = pd.to_datetime(df.index)
            if "amount" in df.columns:
                frames[sym] = pd.to_numeric(df["amount"], errors="coerce")
    return pd.DataFrame(frames).sort_index() if frames else pd.DataFrame()


# ──────────────────────────────────────────────────────────────────────────────
# 子策略1: 多周期动量（风险调整）
# ──────────────────────────────────────────────────────────────────────────────

def calc_momentum(price: pd.DataFrame) -> pd.DataFrame:
    weights = np.array(P.MOMENTUM_WEIGHTS, dtype=float)
    weights /= weights.sum()

    raw_mom = pd.DataFrame(0.0, index=price.index, columns=price.columns)
    for w, wt in zip(P.MOMENTUM_WINDOWS, weights):
        raw_mom += price.pct_change(w) * wt

    # 短期波动率风险调整
    daily_ret = price.pct_change()
    vol = daily_ret.rolling(P.VOLATILITY_WINDOW, min_periods=10).std() * np.sqrt(252)
    vol = vol.replace(0, np.nan)
    return raw_mom / vol


# ──────────────────────────────────────────────────────────────────────────────
# 子策略2: 趋势突破（MACD + 均线多头排列）
# ──────────────────────────────────────────────────────────────────────────────

def calc_trend_break(price: pd.DataFrame) -> pd.DataFrame:
    """
    趋势突破得分:
    - 价格在 MA_FAST > MA_MEDIUM > MA_SLOW 上方 (+1)
    - MACD 金叉 (+1), MACD > 0 (+0.5)
    - 价格创 N 日新高 (+0.5)
    - 归一化到 [-1, 1]
    """
    ma_f = price.rolling(P.MA_FAST, min_periods=P.MA_FAST).mean()
    ma_m = price.rolling(P.MA_MEDIUM, min_periods=P.MA_MEDIUM).mean()
    ma_s = price.rolling(P.MA_SLOW, min_periods=P.MA_SLOW).mean()

    # 均线多头排列
    bull_align = ((ma_f > ma_m) & (ma_m > ma_s)).astype(float)

    # 价格在均线上方
    above_ma = (price > ma_s).astype(float)

    # MACD
    ema_f = price.ewm(span=P.MACD_FAST, adjust=False).mean()
    ema_s = price.ewm(span=P.MACD_SLOW, adjust=False).mean()
    dif = ema_f - ema_s
    dea = dif.ewm(span=P.MACD_SIGNAL, adjust=False).mean()
    macd_hist = (dif - dea) * 2

    # MACD 信号
    macd_positive = (macd_hist > 0).astype(float)
    # MACD 金叉（hist 从负转正）
    macd_cross = ((macd_hist > 0) & (macd_hist.shift(1) <= 0)).astype(float)

    # 创新高
    high_n = price.rolling(20, min_periods=10).max()
    new_high = (price >= high_n * 0.98).astype(float)  # 接近新高也算

    # 综合得分
    score = bull_align * 0.30 + above_ma * 0.20 + macd_positive * 0.25 + new_high * 0.15 + macd_cross * 0.10

    return score


# ──────────────────────────────────────────────────────────────────────────────
# 子策略3: 相对强度（与全池均值对比）
# ──────────────────────────────────────────────────────────────────────────────

def calc_relative_strength(price: pd.DataFrame) -> pd.DataFrame:
    """
    相对强度: 每只ETF的动量 vs 全池平均动量
    超越平均 = 正分
    增加 RSI 超卖加分：相对强度好 + 短期超卖 = 强信号
    """
    ret_n = price.pct_change(P.RS_WINDOW)  # N日收益率
    pool_mean = ret_n.mean(axis=1)
    relative = ret_n.sub(pool_mean, axis=0)

    # 标准化到 [-1, 1]
    rolling_std = relative.rolling(P.RS_WINDOW, min_periods=10).std()
    rolling_std = rolling_std.replace(0, np.nan)
    normalized = (relative / rolling_std).clip(-2, 2) / 2

    # RSI 超卖加分（RSI < 35 时加分）
    delta = price.diff()
    gain = delta.clip(lower=0)
    loss = (-delta).clip(lower=0)
    avg_gain = gain.rolling(14, min_periods=10).mean()
    avg_loss = loss.rolling(14, min_periods=10).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    rsi = 100 - (100 / (1 + rs))
    # RSI 超卖（<35）且相对强度为正 = 潜在反弹信号
    oversold_boost = ((rsi < 35) & (normalized > 0)).astype(float) * 0.15
    # RSI 超买（>70）且相对强度为负 = 减分
    overbought_penalty = ((rsi > 70) & (normalized < 0)).astype(float) * 0.15

    normalized = normalized + oversold_boost - overbought_penalty
    return normalized


# ──────────────────────────────────────────────────────────────────────────────
# 子策略4: 动量加速（二阶导）
# ──────────────────────────────────────────────────────────────────────────────

def calc_momentum_acceleration(price: pd.DataFrame) -> pd.DataFrame:
    """
    动量加速: 短期动量 > 长期动量 → 动量在加速
    正加速 = 趋势加强，值得追
    """
    mom_short = price.pct_change(P.ACCEL_SHORT)
    mom_long  = price.pct_change(P.ACCEL_LONG)

    accel = mom_short - mom_long

    # 标准化
    vol = accel.rolling(20, min_periods=10).std()
    vol = vol.replace(0, np.nan)
    normalized = (accel / vol).clip(-2, 2) / 2

    return normalized


# ──────────────────────────────────────────────────────────────────────────────
# 子策略5: 量价配合
# ──────────────────────────────────────────────────────────────────────────────

def calc_volume_price(price: pd.DataFrame, volume: pd.DataFrame) -> pd.DataFrame:
    """
    量价配合:
    - 放量上涨: 成交量 > MA_VOL 且价格涨 → 强信号
    - 缩量下跌: 成交量 < MA_VOL 且价格跌 → 弱信号
    - 放量下跌: 危险信号
    """
    ret = price.pct_change()

    vol_ma = volume.rolling(P.VOL_MA, min_periods=10).mean()
    vol_ma = vol_ma.replace(0, np.nan)
    vol_ratio = volume / vol_ma

    # 放量上涨
    vol_up = ((vol_ratio > P.VOL_RATIO_THRESHOLD) & (ret > 0)).astype(float)
    # 缩量上涨（健康）
    healthy_up = ((vol_ratio < 1.0) & (vol_ratio > 0.5) & (ret > 0)).astype(float) * 0.5
    # 放量下跌（危险）
    vol_down = ((vol_ratio > P.VOL_RATIO_THRESHOLD) & (ret < 0)).astype(float) * (-1.0)

    score = vol_up + healthy_up + vol_down

    # 平滑
    score = score.rolling(3, min_periods=1).mean()

    return score


def calc_skip_month_momentum(price: pd.DataFrame,
                             windows: list[int],
                             weights: list[float],
                             skip_days: int) -> pd.DataFrame:
    weights_arr = np.array(weights, dtype=float)
    weights_arr /= weights_arr.sum()

    result = pd.DataFrame(0.0, index=price.index, columns=price.columns)
    for window, wt in zip(windows, weights_arr):
        result += (price.shift(skip_days) / price.shift(window) - 1.0) * wt
    return result


def calc_efficiency_ratio(price: pd.Series, window: int) -> pd.Series:
    net_move = price.diff(window).abs()
    path_move = price.diff().abs().rolling(window, min_periods=max(5, window // 2)).sum()
    return (net_move / path_move.replace(0, np.nan)).clip(0.0, 1.0)


# ──────────────────────────────────────────────────────────────────────────────
# 信号生成（多策略融合）
# ──────────────────────────────────────────────────────────────────────────────

def generate_signals(price_qfq: pd.DataFrame, volume: pd.DataFrame) -> pd.DataFrame:
    """
    每日调仓信号:
    1. 计算5个子策略得分
    2. 加权融合
    3. 风险调整（波动率惩罚）
    4. 排名选股
    5. 自适应仓位分配
    """
    logger.info("计算子策略得分...")

    # 计算子策略
    s1 = calc_momentum(price_qfq)                    # 多周期动量
    s2 = calc_trend_break(price_qfq)                 # 趋势突破
    s3 = calc_relative_strength(price_qfq)            # 相对强度
    s4 = calc_momentum_acceleration(price_qfq)        # 动量加速
    s5 = calc_volume_price(price_qfq, volume) if not volume.empty else pd.DataFrame(0.0, index=price_qfq.index, columns=price_qfq.columns)

    # 加权融合
    sw = P.STRAT_WEIGHTS
    combined = (s1 * sw["momentum"] + s2 * sw["trend_break"] +
                s3 * sw["relative_str"] + s4 * sw["momentum_accel"] +
                s5 * sw["volume_price"])

    # 波动率惩罚（高波动降低得分）
    daily_ret = price_qfq.pct_change()
    vol = daily_ret.rolling(P.VOLATILITY_WINDOW, min_periods=10).std() * np.sqrt(252)
    vol = vol.replace(0, np.nan)
    # 波动率惩罚（高波动降低得分）—— 降低惩罚力度
    vol_penalty = 1.0 / (1.0 + vol * 0.2)  # 从0.3降到0.2
    combined = combined * vol_penalty

    # 有效性掩码
    valid_mask = price_qfq.notna().cumsum() >= P.MIN_HISTORY_DAYS

    # 大盘择时
    mkt = P.MARKET_FILTER_SYMBOL
    mkt_price = price_qfq[mkt] if mkt in price_qfq.columns else None
    if mkt_price is not None:
        mkt_ma_s = mkt_price.rolling(P.MARKET_MA_SHORT, min_periods=P.MARKET_MA_SHORT).mean()
        mkt_ma_l = mkt_price.rolling(P.MARKET_MA_LONG, min_periods=P.MARKET_MA_LONG).mean()

    # 每日生成目标权重
    idx = price_qfq.loc[P.BACKTEST_START:P.BACKTEST_END].index
    logger.info("每日调仓信号生成: %d 个交易日", len(idx))

    all_syms = list(price_qfq.columns)
    rows = []

    for dt in idx:
        dt = pd.Timestamp(dt)
        w = {s: 0.0 for s in all_syms}

        # 大盘择时
        is_bull = True
        if mkt_price is not None:
            try:
                ms = float(mkt_ma_s.loc[dt])
                ml = float(mkt_ma_l.loc[dt])
                mp = float(mkt_price.loc[dt])
                is_bull = (not np.isnan(ms)) and ms > ml and mp > ml
            except (KeyError, ValueError):
                pass

        # 熊市：选股池缩减，更严格
        if not is_bull:
            attack_budget_max = 0.75  # 熊市最多75%进攻（放宽）
        else:
            attack_budget_max = 1.0

        # 进攻候选筛选（只从 ATTACK_POOL 中选）
        candidates = []
        for sym in P.ATTACK_POOL:
            if sym not in price_qfq.columns:
                continue
            try:
                if not bool(valid_mask.loc[dt, sym]):
                    continue
                score = float(combined.loc[dt, sym])
                if np.isnan(score):
                    continue
                # 趋势过滤：价格必须在 MA_SLOW 上方 或接近 MA_SLOW（放宽到95%以内）
                ma_s_val = float(price_qfq[sym].rolling(P.MA_SLOW, min_periods=P.MA_SLOW).mean().loc[dt])
                price_val = float(price_qfq.loc[dt, sym])
                if np.isnan(ma_s_val) or price_val < ma_s_val * 0.95:
                    continue  # 排除明显下降趋势的
                candidates.append((sym, score))
            except (KeyError, ValueError):
                continue

        candidates.sort(key=lambda x: x[1], reverse=True)

        # 动态决定持仓数量
        if not candidates:
            # 没有进攻标的，全仓防守
            defense_budget = 1.0
        else:
            # 根据候选平均得分决定仓位
            avg_score = np.mean([s for _, s in candidates[:P.MAX_POSITIONS * 2]])
            if avg_score >= P.SCORE_THRESHOLD_FULL:
                budget_ratio = 1.0
            elif avg_score >= P.SCORE_THRESHOLD_HALF:
                budget_ratio = 0.7  # 提高中间档仓位
            else:
                budget_ratio = 0.4  # 提高低分档仓位

            budget_ratio = min(budget_ratio, attack_budget_max)
            attack_budget = budget_ratio * (1.0 - P.CASH_RESERVE)

            # 选前N只
            top = candidates[:P.MAX_POSITIONS]
            if top:
                # 按得分分配权重（得分高的拿更多，但更均匀）
                scores = np.array([s for _, s in top])
                # 用 softmax 风格分配，温度降低使分配更均匀
                exp_scores = np.exp(scores * 1.5)  # 温度降低，分配更均匀
                weights = exp_scores / exp_scores.sum()

                for (sym, _), weight in zip(top, weights):
                    w[sym] = weight * attack_budget

                defense_budget = 1.0 - attack_budget
            else:
                defense_budget = 1.0

        # 防守仓位分配（剩余资金给债券）
        if defense_budget > 0.01:
            defense_syms = [s for s in P.DEFENSE_POOL if s in price_qfq.columns]
            if defense_syms:
                per_def = defense_budget / len(defense_syms)
                for ds in defense_syms:
                    try:
                        if bool(valid_mask.loc[dt, ds]) and not np.isnan(float(price_qfq.loc[dt, ds])):
                            w[ds] = w.get(ds, 0.0) + per_def
                    except (KeyError, ValueError):
                        pass

        # 归一化
        total = sum(w.values())
        if total > 1e-9:
            w = {k: v / total for k, v in w.items()}

        w["_date"] = dt
        w["_is_bull"] = is_bull
        w["_avg_score"] = avg_score if candidates else 0.0
        rows.append(w)

    tw = pd.DataFrame(rows).set_index("_date")
    tw.index.name = "date"
    # 保留元信息列
    meta_cols = ["_is_bull", "_avg_score"]
    meta_df = tw[meta_cols]
    signal_df = tw.drop(columns=meta_cols).fillna(0.0)

    logger.info("信号生成完成: %d 个交易日, 进攻日 %d 个",
                len(signal_df), int(meta_df["_is_bull"].sum()))
    return signal_df, meta_df


def generate_signals(price_qfq: pd.DataFrame,
                     volume: pd.DataFrame,
                     amount: pd.DataFrame | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Override with a lower-turnover dual-momentum allocator."""
    logger.info("计算子策略得分...")

    s1 = rank_to_score(calc_momentum(price_qfq))
    s2 = rank_to_score(calc_trend_break(price_qfq))
    s3 = rank_to_score(calc_relative_strength(price_qfq))
    s4 = rank_to_score(calc_momentum_acceleration(price_qfq))
    s5_raw = calc_volume_price(price_qfq, volume) if not volume.empty else pd.DataFrame(0.0, index=price_qfq.index, columns=price_qfq.columns)
    s5 = rank_to_score(s5_raw)

    daily_ret = price_qfq.pct_change()
    vol = daily_ret.rolling(P.VOLATILITY_WINDOW, min_periods=10).std() * np.sqrt(252)
    vol = vol.replace(0, np.nan)
    vol_penalty = 1.0 / (1.0 + vol * 0.25)

    ret20 = price_qfq.pct_change(20)
    ret60 = price_qfq.pct_change(60)
    ret120 = price_qfq.pct_change(120)

    abs_mom_raw = (
        ret20 * P.ABS_MOM_WEIGHTS[0] +
        ret60 * P.ABS_MOM_WEIGHTS[1] +
        ret120 * P.ABS_MOM_WEIGHTS[2]
    )
    abs_mom = rank_to_score(abs_mom_raw)
    defense_mom = (
        ret20 * P.DEFENSE_MOM_WEIGHTS[0] +
        ret60 * P.DEFENSE_MOM_WEIGHTS[1] +
        ret120 * P.DEFENSE_MOM_WEIGHTS[2]
    )

    sw = P.STRAT_WEIGHTS
    combined = (
        s1 * sw["momentum"] +
        s2 * sw["trend_break"] +
        s3 * sw["relative_str"] +
        s4 * sw["momentum_accel"] +
        s5 * sw["volume_price"]
    )
    combined = (combined * vol_penalty + abs_mom * 0.35).ewm(span=P.SCORE_SMOOTH_SPAN, adjust=False).mean()

    ma_fast = price_qfq.rolling(P.MA_FAST, min_periods=P.MA_FAST).mean()
    ma_mid = price_qfq.rolling(P.MA_MEDIUM, min_periods=P.MA_MEDIUM).mean()
    ma_slow = price_qfq.rolling(P.MA_SLOW, min_periods=P.MA_SLOW).mean()
    ma120 = price_qfq.rolling(120, min_periods=60).mean()

    valid_mask = price_qfq.notna().cumsum() >= P.MIN_HISTORY_DAYS
    trend_mask = (
        (price_qfq > ma_fast) &
        (ma_fast > ma_mid * 0.995) &
        (ma_mid > ma_slow * 0.99) &
        (ret60 > P.ABS_MOM_THRESHOLD)
    )
    breadth_mask = (price_qfq > ma_mid) & (ret60 > 0)

    mkt = P.MARKET_FILTER_SYMBOL
    mkt_price = price_qfq[mkt] if mkt in price_qfq.columns else None
    if mkt_price is not None:
        mkt_ma_s = mkt_price.rolling(P.MARKET_MA_SHORT, min_periods=P.MARKET_MA_SHORT).mean()
        mkt_ma_l = mkt_price.rolling(P.MARKET_MA_LONG, min_periods=P.MARKET_MA_LONG).mean()
        mkt_er = calc_efficiency_ratio(mkt_price, P.CHOP_WINDOW)
        mkt_ret_chop = mkt_price.pct_change(P.CHOP_WINDOW)
    else:
        mkt_er = pd.Series(index=price_qfq.index, dtype=float)
        mkt_ret_chop = pd.Series(index=price_qfq.index, dtype=float)

    idx = price_qfq.loc[P.BACKTEST_START:P.BACKTEST_END].index
    logger.info("每日调仓信号生成: %d 个交易日", len(idx))

    all_syms = list(price_qfq.columns)
    core_attack_syms = symbols_in_layer(P.ATTACK_POOL, "core")
    dividend_core_syms = symbols_in_categories(core_attack_syms, P.DIVIDEND_CATEGORIES)
    growth_core_syms = [sym for sym in core_attack_syms if sym not in dividend_core_syms]
    fallback_core_syms = symbols_in_categories(growth_core_syms, P.FALLBACK_CATEGORIES)
    pure_growth_core_syms = [sym for sym in growth_core_syms if sym not in fallback_core_syms]
    commodity_attack_syms = symbols_in_layer(P.ATTACK_POOL, "commodity")
    satellite_attack_syms = symbols_in_layer(P.ATTACK_POOL, "satellite")
    core_proxy_syms = [sym for sym in pure_growth_core_syms if sym in price_qfq.columns]
    if not core_proxy_syms:
        core_proxy_syms = [sym for sym in growth_core_syms if sym in price_qfq.columns]
    if core_proxy_syms:
        core_proxy = price_qfq[core_proxy_syms].mean(axis=1)
        core_er = calc_efficiency_ratio(core_proxy, P.CHOP_WINDOW)
        core_ret_chop = core_proxy.pct_change(P.CHOP_WINDOW)
    else:
        core_er = pd.Series(index=price_qfq.index, dtype=float)
        core_ret_chop = pd.Series(index=price_qfq.index, dtype=float)
    rows = []
    prev_target = {s: 0.0 for s in all_syms}
    prev_scores: dict[str, float] = {}
    last_rebalance_dt = None
    rebalance_days = 0

    for dt in idx:
        dt = pd.Timestamp(dt)
        proposed = {s: 0.0 for s in all_syms}

        is_bull = True
        if mkt_price is not None:
            ms = safe_float(mkt_ma_s.loc[dt])
            ml = safe_float(mkt_ma_l.loc[dt])
            mp = safe_float(mkt_price.loc[dt])
            if not np.isnan(ms) and not np.isnan(ml) and not np.isnan(mp):
                is_bull = ms > ml and mp > ml

        breadth_values = []
        candidates = []
        for sym in P.ATTACK_POOL:
            if sym not in price_qfq.columns or not bool(valid_mask.loc[dt, sym]):
                continue

            score = safe_float(combined.loc[dt, sym])
            abs_score = safe_float(abs_mom_raw.loc[dt, sym])
            price_val = safe_float(price_qfq.loc[dt, sym])
            ma120_val = safe_float(ma120.loc[dt, sym])
            if np.isnan(score) or np.isnan(abs_score) or np.isnan(price_val):
                continue

            breadth_values.append(bool(breadth_mask.loc[dt, sym]))
            if not bool(trend_mask.loc[dt, sym]):
                continue
            if abs_score < P.ABS_MOM_THRESHOLD:
                continue
            if not np.isnan(ma120_val) and price_val < ma120_val * 0.985:
                continue

            candidates.append((sym, score))

        candidates.sort(key=lambda x: x[1], reverse=True)
        candidates = select_diversified_top(candidates, P.MAX_POSITIONS, P.ETF_CATEGORY, P.MAX_PER_CATEGORY)

        breadth = float(np.mean(breadth_values)) if breadth_values else 0.0
        leader_scores = [score for _, score in candidates[:max(1, min(2, len(candidates)))]]
        avg_score = float(np.mean(leader_scores)) if leader_scores else 0.0

        if is_bull:
            if breadth >= P.MARKET_BREADTH_FULL and avg_score >= P.LEADER_SCORE_FULL:
                attack_ratio = 1.0
            elif breadth >= P.MARKET_BREADTH_HALF and avg_score >= P.LEADER_SCORE_HALF:
                attack_ratio = 0.72
            elif breadth >= P.MARKET_BREADTH_LOW and avg_score >= P.LEADER_SCORE_LOW:
                attack_ratio = 0.45
            else:
                attack_ratio = 0.0
        else:
            if breadth >= P.MARKET_BREADTH_FULL and avg_score >= P.LEADER_SCORE_FULL:
                attack_ratio = 0.65
            elif breadth >= P.MARKET_BREADTH_HALF and avg_score >= P.LEADER_SCORE_HALF:
                attack_ratio = 0.35
            else:
                attack_ratio = 0.0

        attack_budget = attack_ratio * (1.0 - P.CASH_RESERVE)
        if candidates and attack_budget > 0:
            raw_attack = {}
            for sym, score in candidates:
                vol_val = max(safe_float(vol.loc[dt, sym], 0.25), 0.08)
                abs_score = max(safe_float(abs_mom_raw.loc[dt, sym], 0.0), 0.0)
                raw_attack[sym] = ((max(score, 0.0) + 0.55 + abs_score) ** P.SCORE_POWER) / vol_val
            proposed.update(
                clip_and_normalize_weights(
                    raw_attack,
                    attack_budget,
                    P.MIN_SINGLE_WEIGHT,
                    P.MAX_SINGLE_WEIGHT,
                )
            )

        defense_budget = max(1.0 - sum(proposed.values()), 0.0)
        defense_candidates = []
        for sym in P.DEFENSE_POOL:
            if sym not in price_qfq.columns or not bool(valid_mask.loc[dt, sym]):
                continue
            score = safe_float(defense_mom.loc[dt, sym])
            px = safe_float(price_qfq.loc[dt, sym])
            if np.isnan(score) or np.isnan(px):
                continue
            defense_candidates.append((sym, score))

        defense_candidates.sort(key=lambda x: x[1], reverse=True)
        defense_candidates = defense_candidates[:P.MAX_DEFENSE_POSITIONS]
        if defense_budget > 0 and defense_candidates:
            raw_defense = {}
            for sym, score in defense_candidates:
                vol_val = max(safe_float(vol.loc[dt, sym], 0.12), 0.05)
                raw_defense[sym] = (max(score, 0.0) + 0.35) / vol_val
            proposed.update(
                clip_and_normalize_weights(
                    raw_defense,
                    defense_budget,
                    0.0,
                    P.DEFENSE_MAX_SINGLE_WEIGHT,
                )
            )

        total = sum(proposed.values())
        if total > 1e-9:
            proposed = {k: v / total for k, v in proposed.items()}

        current_scores = {sym: safe_float(combined.loc[dt, sym], -9.0) for sym in all_syms}
        is_schedule_day = dt.weekday() in P.REBALANCE_WEEKDAYS
        days_since_last = 999 if last_rebalance_dt is None else (dt - last_rebalance_dt).days
        attack_prev = sum(prev_target.get(sym, 0.0) for sym in P.ATTACK_POOL)
        emergency_exit = attack_ratio == 0.0 and attack_prev > 0.15
        rebalance_flag = False
        rebalance_turnover = 0.0

        if last_rebalance_dt is None:
            final_weights = proposed
            rebalance_flag = True
        elif emergency_exit:
            final_weights = proposed
            rebalance_flag = True
            rebalance_turnover = sum(abs(proposed.get(s, 0.0) - prev_target.get(s, 0.0)) for s in all_syms)
        elif is_schedule_day and days_since_last >= P.MIN_HOLD_DAYS:
            rebalance_flag, rebalance_turnover = should_rebalance(prev_target, proposed, prev_scores, current_scores)
            final_weights = proposed if rebalance_flag else prev_target.copy()
        else:
            final_weights = prev_target.copy()
            rebalance_turnover = sum(abs(proposed.get(s, 0.0) - prev_target.get(s, 0.0)) for s in all_syms)

        if rebalance_flag:
            last_rebalance_dt = dt
            rebalance_days += 1

        prev_target = final_weights.copy()
        prev_scores = {sym: current_scores.get(sym, -9.0) for sym, wt in final_weights.items() if wt > 1e-6}

        final_weights["_date"] = dt
        final_weights["_is_bull"] = is_bull
        final_weights["_avg_score"] = avg_score
        final_weights["_breadth"] = round(breadth, 4)
        final_weights["_attack_budget"] = round(sum(final_weights.get(sym, 0.0) for sym in P.ATTACK_POOL), 6)
        final_weights["_rebalance_signal"] = int(rebalance_flag)
        final_weights["_rebalance_turnover"] = round(rebalance_turnover, 6)
        rows.append(final_weights)

    tw = pd.DataFrame(rows).set_index("_date")
    tw.index.name = "date"
    meta_cols = ["_is_bull", "_avg_score", "_breadth", "_attack_budget", "_rebalance_signal", "_rebalance_turnover"]
    meta_df = tw[meta_cols]
    signal_df = tw.drop(columns=meta_cols).fillna(0.0)

    logger.info(
        "信号生成完成: %d 个交易日, 风险打开日 %d 个, 实际调仓日 %d 个",
        len(signal_df),
        int(meta_df["_is_bull"].sum()),
        rebalance_days,
    )
    return signal_df, meta_df


# ──────────────────────────────────────────────────────────────────────────────
# 回测引擎
# ──────────────────────────────────────────────────────────────────────────────

def generate_signals(price_qfq: pd.DataFrame,
                     volume: pd.DataFrame,
                     amount: pd.DataFrame | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Final trading allocator tuned for higher return with capped rebalance frequency."""
    logger.info("计算子策略得分...")

    factor_momentum = calc_momentum(price_qfq)
    factor_trend = calc_trend_break(price_qfq)
    factor_rs = calc_relative_strength(price_qfq)
    factor_accel = calc_momentum_acceleration(price_qfq)
    factor_vp = calc_volume_price(price_qfq, volume) if not volume.empty else pd.DataFrame(0.0, index=price_qfq.index, columns=price_qfq.columns)

    combined = (
        factor_momentum * P.STRAT_WEIGHTS["momentum"] +
        factor_trend * P.STRAT_WEIGHTS["trend_break"] +
        factor_rs * P.STRAT_WEIGHTS["relative_str"] +
        factor_accel * P.STRAT_WEIGHTS["momentum_accel"] +
        factor_vp * P.STRAT_WEIGHTS["volume_price"]
    )

    daily_ret = price_qfq.pct_change()
    vol = daily_ret.rolling(P.VOLATILITY_WINDOW, min_periods=10).std() * np.sqrt(252)
    vol = vol.replace(0, np.nan)
    combined = combined * (1.0 / (1.0 + vol * 0.15))

    ma60 = price_qfq.rolling(60, min_periods=60).mean()
    ma_breakout = price_qfq.rolling(P.BREAKOUT_MA_WINDOW, min_periods=max(10, P.BREAKOUT_MA_WINDOW // 2)).mean()
    ret20 = price_qfq.pct_change(20)
    ret60 = price_qfq.pct_change(60)
    ret120 = price_qfq.pct_change(120)
    ret_confirm = price_qfq.pct_change(P.BREAKOUT_CONFIRM_WINDOW)
    er_confirm = price_qfq.diff(P.BREAKOUT_CONFIRM_WINDOW).abs() / (
        price_qfq.diff().abs().rolling(P.BREAKOUT_CONFIRM_WINDOW, min_periods=P.BREAKOUT_CONFIRM_WINDOW).sum().replace(0, np.nan)
    )
    defense_mom = ret20 * 0.20 + ret60 * 0.35 + ret120 * 0.45
    skip_mom = calc_skip_month_momentum(
        price_qfq,
        P.CANARY_MOM_WINDOWS,
        P.CANARY_MOM_WEIGHTS,
        P.CANARY_SKIP_MONTH,
    )
    canary_syms = [sym for sym in P.CANARY_POOL if sym in price_qfq.columns]
    canary_price = price_qfq[canary_syms] if canary_syms else pd.DataFrame(index=price_qfq.index)
    canary_ma = canary_price.rolling(P.CANARY_MA_WINDOW, min_periods=max(60, P.CANARY_MA_WINDOW // 2)).mean() if not canary_price.empty else pd.DataFrame(index=price_qfq.index)

    history_count = price_qfq.notna().cumsum()
    fresh_price_mask = build_fresh_price_mask(price_qfq)
    if amount is None or amount.empty:
        amount = load_amount_matrix(QFQ_DIR)
    if amount.empty:
        amount = (price_qfq * volume).replace([np.inf, -np.inf], np.nan)
    amount = amount.reindex(price_qfq.index).reindex(columns=price_qfq.columns)
    amount_ma = amount.rolling(P.LIQUIDITY_LOOKBACK, min_periods=max(5, P.LIQUIDITY_LOOKBACK // 2)).mean()
    asset_meta = load_filter_meta()

    mkt = P.MARKET_FILTER_SYMBOL
    mkt_price = price_qfq[mkt] if mkt in price_qfq.columns else None
    if mkt_price is not None:
        mkt_ma_s = mkt_price.rolling(P.MARKET_MA_SHORT, min_periods=P.MARKET_MA_SHORT).mean()
        mkt_ma_l = mkt_price.rolling(P.MARKET_MA_LONG, min_periods=P.MARKET_MA_LONG).mean()

    _, _, idx = resolve_backtest_window(price_qfq)
    logger.info("每日调仓信号生成: %d 个交易日", len(idx))

    all_syms = list(price_qfq.columns)
    core_attack_syms = symbols_in_layer(P.ATTACK_POOL, "core")
    dividend_core_syms = symbols_in_categories(core_attack_syms, P.DIVIDEND_CATEGORIES)
    growth_core_syms = [sym for sym in core_attack_syms if sym not in dividend_core_syms]
    fallback_core_syms = symbols_in_categories(growth_core_syms, P.FALLBACK_CATEGORIES)
    pure_growth_core_syms = [sym for sym in growth_core_syms if sym not in fallback_core_syms]
    commodity_attack_syms = symbols_in_layer(P.ATTACK_POOL, "commodity")
    satellite_attack_syms = symbols_in_layer(P.ATTACK_POOL, "satellite")
    if mkt_price is not None:
        mkt_er = calc_efficiency_ratio(mkt_price, P.CHOP_WINDOW)
        mkt_ret_chop = mkt_price.pct_change(P.CHOP_WINDOW)
    else:
        mkt_er = pd.Series(index=price_qfq.index, dtype=float)
        mkt_ret_chop = pd.Series(index=price_qfq.index, dtype=float)
    core_proxy_syms = [sym for sym in pure_growth_core_syms if sym in price_qfq.columns]
    if not core_proxy_syms:
        core_proxy_syms = [sym for sym in growth_core_syms if sym in price_qfq.columns]
    if core_proxy_syms:
        core_proxy = price_qfq[core_proxy_syms].mean(axis=1)
        core_er = calc_efficiency_ratio(core_proxy, P.CHOP_WINDOW)
        core_ret_chop = core_proxy.pct_change(P.CHOP_WINDOW)
    else:
        core_er = pd.Series(index=price_qfq.index, dtype=float)
        core_ret_chop = pd.Series(index=price_qfq.index, dtype=float)
    rows = []
    prev_target = {s: 0.0 for s in all_syms}
    prev_scores: dict[str, float] = {}
    last_rebalance_dt = None
    rebalance_days = 0

    for dt in idx:
        dt = pd.Timestamp(dt)
        proposed = {s: 0.0 for s in all_syms}

        is_bull = True
        if mkt_price is not None:
            ms = safe_float(mkt_ma_s.loc[dt])
            ml = safe_float(mkt_ma_l.loc[dt])
            mp = safe_float(mkt_price.loc[dt])
            if not np.isnan(ms) and not np.isnan(ml) and not np.isnan(mp):
                is_bull = ms > ml and mp > ml

        canary_breadth = 1.0
        if canary_syms:
            canary_flags = []
            for sym in canary_syms:
                if sym in fresh_price_mask.columns and not bool(fresh_price_mask.loc[dt, sym]):
                    continue
                canary_mom = safe_float(skip_mom.loc[dt, sym])
                canary_px = safe_float(price_qfq.loc[dt, sym])
                canary_ma_val = safe_float(canary_ma.loc[dt, sym]) if sym in canary_ma.columns else np.nan
                if np.isnan(canary_mom) or np.isnan(canary_px):
                    continue
                trend_ok = np.isnan(canary_ma_val) or canary_px >= canary_ma_val
                canary_flags.append(canary_mom > 0 and trend_ok)
            if canary_flags:
                canary_breadth = float(np.mean(canary_flags))

        mkt_er_val = safe_float(mkt_er.loc[dt]) if dt in mkt_er.index else np.nan
        core_er_val = safe_float(core_er.loc[dt]) if dt in core_er.index else np.nan
        mkt_ret_chop_val = safe_float(mkt_ret_chop.loc[dt]) if dt in mkt_ret_chop.index else np.nan
        core_ret_chop_val = safe_float(core_ret_chop.loc[dt]) if dt in core_ret_chop.index else np.nan
        is_choppy = False
        if not np.isnan(mkt_er_val) and not np.isnan(core_er_val):
            low_trend = mkt_er_val <= P.CHOP_ER_LOW and core_er_val <= P.CHOP_ER_LOW
            neutral_trend = (
                mkt_er_val <= P.CHOP_ER_MID and
                core_er_val <= P.CHOP_ER_MID and
                abs(safe_float(mkt_ret_chop_val, 0.0)) <= P.CHOP_NEUTRAL_RETURN and
                abs(safe_float(core_ret_chop_val, 0.0)) <= P.CHOP_NEUTRAL_RETURN
            )
            is_choppy = low_trend or neutral_trend

        layer_candidates = {"core": [], "commodity": [], "satellite": []}
        for sym in P.ATTACK_POOL:
            if sym not in price_qfq.columns:
                continue
            if sym in fresh_price_mask.columns and not bool(fresh_price_mask.loc[dt, sym]):
                continue
            if not passes_asset_filters(sym, dt, history_count, amount_ma, asset_meta):
                continue

            score = safe_float(combined.loc[dt, sym])
            px = safe_float(price_qfq.loc[dt, sym])
            ma_val = safe_float(ma60.loc[dt, sym])
            ret20_val = safe_float(ret20.loc[dt, sym])
            ret60_val = safe_float(ret60.loc[dt, sym])
            ret_confirm_val = safe_float(ret_confirm.loc[dt, sym])
            ma_breakout_val = safe_float(ma_breakout.loc[dt, sym])
            er_confirm_val = safe_float(er_confirm.loc[dt, sym], 0.0)
            if np.isnan(score) or np.isnan(px) or np.isnan(ma_val) or np.isnan(ret20_val) or np.isnan(ret60_val):
                continue
            if px < ma_val * P.ATTACK_MA_FLOOR:
                continue
            if ret20_val < P.ATTACK_RET20_FLOOR:
                continue
            if ret60_val < P.ATTACK_RET60_FLOOR:
                continue
            skip_val = safe_float(skip_mom.loc[dt, sym], 0.0)
            if skip_val < P.MIN_SKIP_MOM_FILTER:
                continue
            category = P.ETF_CATEGORY.get(sym, "")
            needs_breakout_confirm = (
                category in P.HIGH_BETA_CATEGORIES and
                (is_choppy or (not is_bull) or canary_breadth < P.CANARY_RISK_ON_THRESHOLD)
            )
            if needs_breakout_confirm:
                if np.isnan(ma_breakout_val) or px < ma_breakout_val:
                    continue
                if np.isnan(ret_confirm_val) or ret_confirm_val < P.BREAKOUT_RET_MIN:
                    continue
                if np.isnan(er_confirm_val) or er_confirm_val < P.BREAKOUT_ER_MIN:
                    continue
            layer = P.ETF_LAYER.get(sym, "core")
            if layer in layer_candidates:
                layer_candidates[layer].append((sym, score))

        for layer in layer_candidates:
            layer_candidates[layer].sort(key=lambda x: x[1], reverse=True)

        dividend_candidates_all = [
            (sym, score)
            for sym, score in layer_candidates["core"]
            if P.ETF_CATEGORY.get(sym, "") in P.DIVIDEND_CATEGORIES
        ]
        growth_core_candidates_all = [
            (sym, score)
            for sym, score in layer_candidates["core"]
            if P.ETF_CATEGORY.get(sym, "") not in P.DIVIDEND_CATEGORIES
        ]
        fallback_candidates_all = [
            (sym, score)
            for sym, score in growth_core_candidates_all
            if P.ETF_CATEGORY.get(sym, "") in P.FALLBACK_CATEGORIES
        ]
        pure_growth_candidates_all = [
            (sym, score)
            for sym, score in growth_core_candidates_all
            if P.ETF_CATEGORY.get(sym, "") not in P.FALLBACK_CATEGORIES
        ]
        core_candidates = select_diversified_top(
            growth_core_candidates_all,
            P.CORE_TOP_N,
            P.ETF_CATEGORY,
            P.MAX_PER_CATEGORY,
            P.ETF_LAYER,
            P.BUCKET_LIMITS,
        )
        dividend_candidates = select_diversified_top(
            dividend_candidates_all,
            P.DIVIDEND_TOP_N,
            P.ETF_CATEGORY,
            P.MAX_PER_CATEGORY,
            P.ETF_LAYER,
            P.BUCKET_LIMITS,
        )
        fallback_candidates = select_diversified_top(
            fallback_candidates_all,
            P.FALLBACK_TOP_N,
            P.ETF_CATEGORY,
            P.MAX_PER_CATEGORY,
            P.ETF_LAYER,
            P.BUCKET_LIMITS,
        )
        commodity_candidates = select_diversified_top(
            layer_candidates["commodity"],
            P.COMMODITY_TOP_N,
            P.ETF_CATEGORY,
            P.MAX_PER_CATEGORY,
            P.ETF_LAYER,
            P.BUCKET_LIMITS,
        )
        satellite_candidates = select_diversified_top(
            layer_candidates["satellite"],
            P.SATELLITE_TOP_N,
            P.ETF_CATEGORY,
            P.MAX_PER_CATEGORY,
            P.ETF_LAYER,
            P.BUCKET_LIMITS,
        )

        candidates = core_candidates + dividend_candidates + fallback_candidates + commodity_candidates + satellite_candidates
        core_avg_score = float(np.mean([score for _, score in core_candidates])) if core_candidates else -9.0
        dividend_avg_score = float(np.mean([score for _, score in dividend_candidates])) if dividend_candidates else -9.0
        fallback_avg_score = float(np.mean([score for _, score in fallback_candidates])) if fallback_candidates else -9.0
        commodity_score = commodity_candidates[0][1] if commodity_candidates else -9.0
        satellite_score = satellite_candidates[0][1] if satellite_candidates else -9.0
        core_breadth = float(len(growth_core_candidates_all)) / max(len(growth_core_syms), 1)
        dividend_breadth = float(len(dividend_candidates_all)) / max(len(dividend_core_syms), 1) if dividend_core_syms else 0.0
        fallback_breadth = float(len(fallback_candidates_all)) / max(len(fallback_core_syms), 1) if fallback_core_syms else 0.0
        market_strength = core_breadth * 0.65 + canary_breadth * 0.35
        value_regime = (
            (dividend_breadth >= 0.25 or fallback_breadth >= 0.20) and
            fallback_avg_score >= P.FALLBACK_MIN_SCORE and
            dividend_avg_score >= P.DIVIDEND_MIN_SCORE and
            canary_breadth < P.CANARY_RISK_ON_THRESHOLD
        )
        if P.VALUE_ATTACK_CAP >= 0.999 and P.VALUE_DIVIDEND_BOOST <= 0 and P.VALUE_FALLBACK_BOOST <= 0:
            value_regime = False
        weak_regime = (
            canary_breadth <= P.WEAK_REGIME_CANARY_MAX and
            core_breadth <= P.WEAK_REGIME_CORE_MAX and
            (is_choppy or not is_bull)
        )
        effective_core_score = max(
            core_avg_score,
            dividend_avg_score * 0.92 if dividend_candidates else -9.0,
            fallback_avg_score * 0.95 if fallback_candidates else -9.0,
        )
        avg_score = (
            effective_core_score * 0.48 +
            max(dividend_avg_score, 0.0) * 0.17 +
            max(fallback_avg_score, 0.0) * 0.15 +
            max(commodity_score, 0.0) * 0.12 +
            max(satellite_score, 0.0) * 0.08
        )

        has_attack_anchor = (
            (core_candidates and core_avg_score >= P.CORE_MIN_SCORE) or
            (dividend_candidates and dividend_avg_score >= P.DIVIDEND_MIN_SCORE) or
            (fallback_candidates and fallback_avg_score >= P.FALLBACK_MIN_SCORE)
        )
        if has_attack_anchor and market_strength >= P.MIN_ATTACK_MARKET_STRENGTH:
            if avg_score >= P.ATTACK_FULL_THRESHOLD and core_breadth >= P.MIN_CORE_BREADTH:
                attack_ratio = P.ATTACK_FULL_RATIO
            elif avg_score >= P.ATTACK_HALF_THRESHOLD:
                attack_ratio = P.ATTACK_HALF_RATIO
            elif avg_score >= P.ATTACK_LOW_THRESHOLD:
                attack_ratio = P.ATTACK_LOW_RATIO
            else:
                attack_ratio = 0.0
        else:
            attack_ratio = 0.0

        if not is_bull:
            attack_ratio = min(attack_ratio, P.BEAR_ATTACK_CAP)
        if canary_breadth < P.CANARY_RISK_MID_THRESHOLD:
            attack_ratio = min(attack_ratio, P.CANARY_ATTACK_CAP_LOW)
        elif canary_breadth < P.CANARY_RISK_ON_THRESHOLD:
            attack_ratio = min(attack_ratio, P.CANARY_ATTACK_CAP_MID)
        if value_regime:
            attack_ratio = min(attack_ratio, P.VALUE_ATTACK_CAP)
        if is_choppy:
            attack_ratio = min(attack_ratio, P.CHOP_ATTACK_CAP)
        if weak_regime:
            attack_ratio = min(attack_ratio, P.WEAK_REGIME_ATTACK_CAP)

        attack_budget = attack_ratio * (1.0 - P.CASH_RESERVE)
        if candidates and attack_budget > 0:
            sleeve_targets = {"core": P.CORE_TARGET_SHARE, "dividend": 0.0, "fallback": 0.0, "commodity": 0.0, "satellite": 0.0}
            if dividend_candidates and dividend_avg_score >= P.DIVIDEND_MIN_SCORE and canary_breadth >= P.DIVIDEND_CANARY_THRESHOLD:
                sleeve_targets["dividend"] = P.DIVIDEND_TARGET_SHARE
                if not is_bull or canary_breadth < P.CANARY_RISK_ON_THRESHOLD:
                    sleeve_targets["dividend"] = max(sleeve_targets["dividend"], P.DIVIDEND_WEAK_TARGET_SHARE)
                if is_choppy:
                    sleeve_targets["dividend"] = max(sleeve_targets["dividend"], P.DIVIDEND_CHOP_TARGET_SHARE)
            if fallback_candidates and fallback_avg_score >= P.FALLBACK_MIN_SCORE:
                sleeve_targets["fallback"] = P.FALLBACK_TARGET_SHARE
                if not is_bull or canary_breadth < P.CANARY_RISK_ON_THRESHOLD or market_strength < max(P.MIN_ATTACK_MARKET_STRENGTH, 0.18):
                    sleeve_targets["fallback"] = max(sleeve_targets["fallback"], P.FALLBACK_WEAK_TARGET_SHARE)
                if is_choppy or fallback_breadth >= 0.20:
                    sleeve_targets["fallback"] = max(sleeve_targets["fallback"], P.FALLBACK_CHOP_TARGET_SHARE)
            if value_regime:
                sleeve_targets["dividend"] = max(sleeve_targets["dividend"], P.DIVIDEND_TARGET_SHARE + P.VALUE_DIVIDEND_BOOST)
                sleeve_targets["fallback"] = max(sleeve_targets["fallback"], P.FALLBACK_TARGET_SHARE + P.VALUE_FALLBACK_BOOST)
            if weak_regime:
                sleeve_targets["dividend"] = max(sleeve_targets["dividend"], P.DIVIDEND_WEAK_TARGET_SHARE)
                sleeve_targets["fallback"] = max(sleeve_targets["fallback"], P.FALLBACK_WEAK_TARGET_SHARE)
            if commodity_candidates and commodity_score >= P.MIN_COMMODITY_SCORE:
                sleeve_targets["commodity"] = P.COMMODITY_TARGET_SHARE
                if not is_bull:
                    sleeve_targets["commodity"] *= P.COMMODITY_BEAR_SHARE_MULTIPLIER
                elif canary_breadth < P.CANARY_RISK_ON_THRESHOLD:
                    sleeve_targets["commodity"] *= P.COMMODITY_WEAK_SHARE_MULTIPLIER
                if is_choppy:
                    sleeve_targets["commodity"] *= P.CHOP_COMMODITY_MULTIPLIER
                if value_regime or weak_regime:
                    sleeve_targets["commodity"] *= 0.75
            if (
                satellite_candidates and
                satellite_score >= P.MIN_SATELLITE_SCORE and
                is_bull and
                canary_breadth >= P.SATELLITE_CANARY_THRESHOLD
            ):
                sleeve_targets["satellite"] = P.SATELLITE_TARGET_SHARE
            if is_choppy:
                sleeve_targets["satellite"] = 0.0

            active_non_core = sleeve_targets["dividend"] + sleeve_targets["fallback"] + sleeve_targets["commodity"] + sleeve_targets["satellite"]
            sleeve_targets["core"] = max(1.0 - active_non_core, 0.0)

            sleeve_map = {
                "core": core_candidates,
                "dividend": dividend_candidates,
                "fallback": fallback_candidates,
                "commodity": commodity_candidates,
                "satellite": satellite_candidates,
            }
            allocated_budget = 0.0
            for layer, layer_target in sleeve_targets.items():
                if layer_target <= 0:
                    continue
                layer_picks = sleeve_map[layer]
                if not layer_picks:
                    continue
                sleeve_budget = attack_budget * layer_target
                raw_attack = {}
                for sym, score in layer_picks:
                    vol_val = max(safe_float(vol.loc[dt, sym], 0.25), 0.08)
                    layer_temp = P.ATTACK_TEMP + (0.10 if layer == "satellite" else 0.0)
                    raw_attack[sym] = np.exp(score * layer_temp) / vol_val
                layer_weights = clip_and_normalize_weights(
                    raw_attack,
                    sleeve_budget,
                    0.0,
                    P.ATTACK_MAX_SINGLE,
                )
                allocated_budget += sum(layer_weights.values())
                for sym, wt in layer_weights.items():
                    proposed[sym] = proposed.get(sym, 0.0) + wt

            residual_budget = max(attack_budget - allocated_budget, 0.0)
            if residual_budget > 1e-6 and core_candidates:
                raw_core = {}
                for sym, score in core_candidates:
                    vol_val = max(safe_float(vol.loc[dt, sym], 0.25), 0.08)
                    raw_core[sym] = np.exp(score * P.ATTACK_TEMP) / vol_val
                core_residual = clip_and_normalize_weights(
                    raw_core,
                    residual_budget,
                    0.0,
                    P.ATTACK_MAX_SINGLE,
                )
                for sym, wt in core_residual.items():
                    proposed[sym] = proposed.get(sym, 0.0) + wt

        defense_budget = max(1.0 - sum(proposed.values()), 0.0)
        defense_candidates = []
        for sym in P.DEFENSE_POOL:
            if sym not in price_qfq.columns:
                continue
            if sym in fresh_price_mask.columns and not bool(fresh_price_mask.loc[dt, sym]):
                continue
            if not passes_asset_filters(sym, dt, history_count, amount_ma, asset_meta):
                continue
            score = safe_float(defense_mom.loc[dt, sym], -9.0)
            px = safe_float(price_qfq.loc[dt, sym])
            if np.isnan(px):
                continue
            defense_candidates.append((sym, score))

        defense_candidates.sort(key=lambda x: x[1], reverse=True)
        defense_candidates = defense_candidates[:P.DEFENSE_TOP_N]
        if defense_candidates and defense_budget > 0 and defense_candidates[0][1] > P.DEFENSE_MIN_SCORE:
            raw_defense = {}
            for sym, score in defense_candidates:
                vol_val = max(safe_float(vol.loc[dt, sym], 0.10), 0.05)
                raw_defense[sym] = (max(score, 0.0) + 0.20) / vol_val
            proposed.update(
                clip_and_normalize_weights(
                    raw_defense,
                    defense_budget,
                    0.0,
                    0.80,
                )
            )

        total = sum(proposed.values())
        if total > 1e-9:
            proposed = {k: v / total for k, v in proposed.items()}
        proposed, practical_summary = apply_practical_weight_constraints(prev_target, proposed)

        current_scores = {sym: safe_float(combined.loc[dt, sym], -9.0) for sym in all_syms}
        is_schedule_day = dt.weekday() in P.REBALANCE_DAYS_CFG
        days_since_last = 999 if last_rebalance_dt is None else (dt - last_rebalance_dt).days
        prev_attack = sum(prev_target.get(sym, 0.0) for sym in P.ATTACK_POOL)
        emergency_exit = attack_ratio <= P.EMERGENCY_ATTACK_RATIO and prev_attack > P.EMERGENCY_PREV_ATTACK
        rebalance_flag = False
        rebalance_turnover = 0.0

        if last_rebalance_dt is None:
            final_weights = proposed
            rebalance_flag = True
        elif emergency_exit:
            final_weights = proposed
            rebalance_flag = True
            rebalance_turnover = sum(abs(proposed.get(s, 0.0) - prev_target.get(s, 0.0)) for s in all_syms)
        elif is_schedule_day and days_since_last >= P.REBALANCE_MIN_HOLD_DAYS:
            threshold_mult = P.CHOP_TURNOVER_MULTIPLIER if is_choppy else 1.0
            rebalance_flag, rebalance_turnover = should_rebalance(
                prev_target,
                proposed,
                prev_scores,
                current_scores,
                turnover_threshold=P.TURNOVER_THRESHOLD * threshold_mult,
                min_rebalance_turnover=P.MIN_REBALANCE_TURNOVER * threshold_mult,
                switch_score_gap=P.SWITCH_SCORE_GAP * (P.CHOP_SWITCH_GAP_MULTIPLIER if is_choppy else 1.0),
                exit_score_gap=P.EXIT_SCORE_GAP,
            )
            final_weights = proposed if rebalance_flag else prev_target.copy()
        else:
            final_weights = prev_target.copy()
            rebalance_turnover = sum(abs(proposed.get(s, 0.0) - prev_target.get(s, 0.0)) for s in all_syms)

        if rebalance_flag:
            last_rebalance_dt = dt
            rebalance_days += 1

        prev_target = final_weights.copy()
        prev_scores = {sym: current_scores.get(sym, -9.0) for sym, wt in final_weights.items() if wt > 1e-6}

        final_weights["_date"] = dt
        final_weights["_is_bull"] = is_bull
        final_weights["_is_choppy"] = int(is_choppy)
        final_weights["_avg_score"] = avg_score
        final_weights["_breadth"] = round(market_strength, 4)
        final_weights["_attack_budget"] = round(sum(final_weights.get(sym, 0.0) for sym in P.ATTACK_POOL), 6)
        final_weights["_rebalance_signal"] = int(rebalance_flag)
        final_weights["_rebalance_turnover"] = round(rebalance_turnover, 6)
        final_weights["_practical_skipped"] = int(practical_summary.get("skipped_change_count", 0))
        rows.append(final_weights)

    tw = pd.DataFrame(rows).set_index("_date")
    tw.index.name = "date"
    meta_cols = ["_is_bull", "_is_choppy", "_avg_score", "_breadth", "_attack_budget", "_rebalance_signal", "_rebalance_turnover", "_practical_skipped"]
    meta_df = tw[meta_cols]
    signal_df = tw.drop(columns=meta_cols).fillna(0.0)

    logger.info(
        "信号生成完成: %d 个交易日, 风险打开日 %d 个, 实际调仓日 %d 个",
        len(signal_df),
        int(meta_df["_is_bull"].sum()),
        rebalance_days,
    )
    return signal_df, meta_df


def run_backtest(target_weights: pd.DataFrame,
                 price_qfq: pd.DataFrame,
                 meta_df: pd.DataFrame = None,
                 start: str = None,
                 end:   str = None) -> tuple:
    """
    回测引擎（T+1 执行版）:
    - T 日收盘后根据当天数据生成调仓信号
    - T+1 日按收盘价执行交易
    - 这样模拟实际操作：收盘后看信号 → 次日收盘前下单
    """
    start, end, _ = resolve_backtest_window(price_qfq, start=start, end=end)
    price_for_valuation = price_qfq.ffill()
    tradeable_mask = build_fresh_price_mask(price_qfq)

    cash: float = P.INITIAL_CAPITAL
    holdings: dict = {}
    portfolio_records = []
    trade_records     = []
    weight_records    = []
    signal_records    = []

    all_days = price_qfq.loc[start:end].index

    # T+1 执行：信号日期 shift(1)，即 T 日的信号在 T+1 执行
    # target_weights 的 index 是信号生成日（T日）
    # 实际交易发生在下一个交易日（T+1日）
    signal_dates = set(target_weights.index)

    # 建立 T 信号 → T+1 执行日 的映射
    trade_map = {}  # 执行日 → 信号日
    sorted_signals = sorted(signal_dates)
    for i, sig_date in enumerate(sorted_signals):
        # 找 sig_date 之后第一个交易日作为执行日
        exec_date = None
        for d in all_days:
            if d > sig_date:
                exec_date = d
                break
        if exec_date is not None:
            trade_map[exec_date] = sig_date

    # 跟踪回撤
    peak_value = P.INITIAL_CAPITAL

    for dt in all_days:
        # 当日持仓市值（用当天收盘价）
        hv = sum(
            holdings[s] * float(price_for_valuation.loc[dt, s])
            for s in holdings
            if s in price_for_valuation.columns and not np.isnan(float(price_for_valuation.loc[dt, s]))
        ) if holdings else 0.0
        total = cash + hv

        # 回撤控制
        if total > peak_value:
            peak_value = total
        current_dd = (peak_value - total) / peak_value if peak_value > 0 else 0.0

        portfolio_records.append({
            "date": dt, "total_value": total, "cash": cash, "holdings_value": hv,
            "drawdown": round(current_dd, 6),
        })

        # 每日持仓权重
        w_rec = {"date": dt}
        if total > 0:
            w_rec["cash_pct"] = round(cash / total * 100, 2)
            for sym in price_qfq.columns:
                if sym in holdings and sym in price_qfq.columns:
                    try:
                        p = float(price_for_valuation.loc[dt, sym])
                        if not np.isnan(p):
                            w_rec[sym] = round(holdings[sym] * p / total * 100, 2)
                    except KeyError:
                        pass
                else:
                    w_rec[sym] = 0.0
        weight_records.append(w_rec)

        # 非执行日跳过交易
        if dt not in trade_map:
            continue

        # 获取 T 日生成的信号
        sig_date = trade_map[dt]

        # 硬止损：回撤超30%清仓
        if current_dd >= P.DRAWDOWN_HARD_LIMIT:
            for sym in list(holdings.keys()):
                try:
                    if sym in tradeable_mask.columns and not bool(tradeable_mask.loc[dt, sym]):
                        continue
                    price_raw = float(price_qfq.loc[dt, sym])
                except KeyError:
                    continue
                if np.isnan(price_raw) or price_raw <= 0:
                    continue
                exec_p = price_raw * (1 - P.SLIPPAGE_RATE)
                sell_sh = holdings.get(sym, 0.0)
                if sell_sh < 0.001:
                    continue
                comm = sell_sh * exec_p * P.COMMISSION_RATE
                cash += sell_sh * exec_p - comm
                trade_records.append({
                    "date": dt, "signal_date": sig_date, "symbol": sym, "name": P.ETF_NAMES.get(sym, sym),
                    "direction": "止损卖出", "exec_price": round(exec_p, 4),
                    "shares": round(sell_sh, 2), "amount": round(sell_sh * exec_p, 2),
                    "commission": round(comm, 4),
                })
            holdings.clear()
            continue

        # 软止损：回撤超20%减仓
        if current_dd >= P.DRAWDOWN_SOFT_LIMIT:
            for sym in list(holdings.keys()):
                try:
                    if sym in tradeable_mask.columns and not bool(tradeable_mask.loc[dt, sym]):
                        continue
                    price_raw = float(price_qfq.loc[dt, sym])
                except KeyError:
                    continue
                if np.isnan(price_raw) or price_raw <= 0:
                    continue
                exec_p = price_raw * (1 - P.SLIPPAGE_RATE)
                sell_sh = holdings.get(sym, 0.0) * 0.5
                if sell_sh < 0.001:
                    continue
                comm = sell_sh * exec_p * P.COMMISSION_RATE
                cash += sell_sh * exec_p - comm
                holdings[sym] = holdings.get(sym, 0.0) - sell_sh
                trade_records.append({
                    "date": dt, "signal_date": sig_date, "symbol": sym, "name": P.ETF_NAMES.get(sym, sym),
                    "direction": "减仓卖出", "exec_price": round(exec_p, 4),
                    "shares": round(sell_sh, 2), "amount": round(sell_sh * exec_p, 2),
                    "commission": round(comm, 4),
                })
            holdings = {s: sh for s, sh in holdings.items() if sh >= 0.001}

        target_w = target_weights.loc[sig_date].to_dict()

        # 软止损期间降低进攻仓位
        if current_dd >= P.DRAWDOWN_SOFT_LIMIT:
            for sym in P.ATTACK_POOL:
                if sym in target_w:
                    target_w[sym] *= 0.5
            total_attack = sum(target_w.get(s, 0) for s in P.ATTACK_POOL)
            gap = 1.0 - sum(target_w.values())
            for sym in P.DEFENSE_POOL:
                if sym in target_w:
                    target_w[sym] += gap / max(len(P.DEFENSE_POOL), 1)

        # 当前实际权重
        curr_w: dict = {}
        for s, sh in holdings.items():
            if s in price_for_valuation.columns:
                try:
                    p = float(price_for_valuation.loc[dt, s])
                    if not np.isnan(p) and total > 0:
                        curr_w[s] = sh * p / total
                except KeyError:
                    pass

        # 换手阈值检查
        all_s = set(target_w) | set(curr_w)
        if not any(abs(target_w.get(s, 0) - curr_w.get(s, 0)) >= P.TURNOVER_THRESHOLD
                   for s in all_s):
            continue

        # 卖出（T+1 日收盘价）
        for sym in list(holdings.keys()):
            try:
                if sym in tradeable_mask.columns and not bool(tradeable_mask.loc[dt, sym]):
                    continue
                price_raw = float(price_qfq.loc[dt, sym])
            except KeyError:
                continue
            if np.isnan(price_raw) or price_raw <= 0:
                continue

            exec_p   = price_raw * (1 - P.SLIPPAGE_RATE)
            curr_val = holdings[sym] * price_raw
            new_val  = total * target_w.get(sym, 0.0)
            delta    = new_val - curr_val

            if delta < -1.0:
                sell_sh = min(abs(delta) / exec_p, holdings.get(sym, 0.0))
                if sell_sh < 0.001:
                    continue
                comm = sell_sh * exec_p * P.COMMISSION_RATE
                cash += sell_sh * exec_p - comm
                holdings[sym] = holdings.get(sym, 0.0) - sell_sh
                trade_records.append({
                    "date": dt, "signal_date": sig_date, "symbol": sym, "name": P.ETF_NAMES.get(sym, sym),
                    "direction": "卖出", "exec_price": round(exec_p, 4),
                    "shares": round(sell_sh, 2), "amount": round(sell_sh * exec_p, 2),
                    "commission": round(comm, 4),
                })

            if holdings.get(sym, 0.0) < 0.001:
                holdings.pop(sym, None)

        # 买入（T+1 日收盘价）
        for sym, tgt in target_w.items():
            if tgt <= 0:
                continue
            try:
                if sym in tradeable_mask.columns and not bool(tradeable_mask.loc[dt, sym]):
                    continue
                price_raw = float(price_qfq.loc[dt, sym])
            except KeyError:
                continue
            if np.isnan(price_raw) or price_raw <= 0:
                continue

            exec_p   = price_raw * (1 + P.SLIPPAGE_RATE)
            curr_val = holdings.get(sym, 0.0) * price_raw
            new_val  = total * tgt
            delta    = new_val - curr_val

            if delta > 1.0:
                buy_sh = min(delta, cash * 0.999) / exec_p
                comm   = buy_sh * exec_p * P.COMMISSION_RATE
                if buy_sh * exec_p + comm > cash:
                    buy_sh = cash / (exec_p * (1 + P.COMMISSION_RATE))
                    comm   = buy_sh * exec_p * P.COMMISSION_RATE
                if buy_sh < 0.001:
                    continue
                cash -= buy_sh * exec_p + comm
                holdings[sym] = holdings.get(sym, 0.0) + buy_sh
                trade_records.append({
                    "date": dt, "signal_date": sig_date, "symbol": sym, "name": P.ETF_NAMES.get(sym, sym),
                    "direction": "买入", "exec_price": round(exec_p, 4),
                    "shares": round(buy_sh, 2), "amount": round(buy_sh * exec_p, 2),
                    "commission": round(comm, 4),
                })

    portfolio_df = pd.DataFrame(portfolio_records).set_index("date")
    if not portfolio_df.empty:
        portfolio_df["daily_pnl"] = portfolio_df["total_value"].diff().fillna(0.0)
        portfolio_df["daily_return"] = portfolio_df["total_value"].pct_change().fillna(0.0)
    trades_df    = pd.DataFrame(trade_records)
    weights_df   = pd.DataFrame(weight_records).set_index("date") if weight_records else pd.DataFrame()
    if not trades_df.empty:
        trades_df["date"] = pd.to_datetime(trades_df["date"])
        trades_df["signal_date"] = pd.to_datetime(trades_df["signal_date"])
    return portfolio_df, trades_df, weights_df


# ──────────────────────────────────────────────────────────────────────────────
# 绩效指标
# ──────────────────────────────────────────────────────────────────────────────

def compute_metrics(portfolio_df: pd.DataFrame, trades_df: pd.DataFrame,
                    benchmark_close: pd.Series) -> dict:
    pv  = portfolio_df["total_value"]
    nav = pv / P.INITIAL_CAPITAL

    n_days       = max((pv.index[-1] - pv.index[0]).days, 1)
    total_return = pv.iloc[-1] / P.INITIAL_CAPITAL - 1.0
    annual_return = (1 + total_return) ** (365 / n_days) - 1.0

    rolling_max  = nav.cummax()
    drawdown     = (nav - rolling_max) / rolling_max
    max_drawdown = drawdown.min()

    daily_ret = portfolio_df["daily_return"].dropna() if "daily_return" in portfolio_df.columns else nav.pct_change().dropna()
    rf_daily  = 0.02 / 252
    excess    = daily_ret - rf_daily
    sharpe    = (excess.mean() / excess.std() * np.sqrt(252)) if excess.std() > 0 else 0.0
    downside = excess.clip(upper=0)
    downside_std = np.sqrt((downside.pow(2)).mean())
    sortino = (excess.mean() / downside_std * np.sqrt(252)) if downside_std > 0 else 0.0
    calmar    = annual_return / abs(max_drawdown) if max_drawdown != 0 else 0.0

    # 最大回撤持续天数
    dd_end_idx = drawdown.idxmin()
    dd_start_idx = nav[:dd_end_idx].idxmax()
    dd_duration = (dd_end_idx - dd_start_idx).days

    # 胜率
    win_rate = 0.0
    total_trades = 0
    if not trades_df.empty:
        buys  = trades_df[trades_df["direction"] == "买入"]
        sells = trades_df[trades_df["direction"] == "卖出"]
        total_trades = len(buys)
        pairs = 0; wins = 0
        for sym in trades_df["symbol"].unique():
            bp = buys[buys["symbol"]  == sym]["exec_price"].values
            sp = sells[sells["symbol"] == sym]["exec_price"].values
            n  = min(len(bp), len(sp))
            for i in range(n):
                pairs += 1
                if sp[i] > bp[i]:
                    wins += 1
        win_rate = wins / pairs if pairs > 0 else 0.0

    # 盈亏比
    profit_loss_ratio = 0.0
    if not trades_df.empty and total_trades > 0:
        buys  = trades_df[trades_df["direction"] == "买入"]
        sells = trades_df[trades_df["direction"] == "卖出"]
        total_profit = 0.0
        total_loss = 0.0
        for sym in trades_df["symbol"].unique():
            bp = buys[buys["symbol"]  == sym]["exec_price"].values
            sp = sells[sells["symbol"] == sym]["exec_price"].values
            n  = min(len(bp), len(sp))
            for i in range(n):
                pnl = (sp[i] - bp[i]) / bp[i]
                if pnl > 0:
                    total_profit += pnl
                else:
                    total_loss += abs(pnl)
        if total_loss > 0:
            profit_loss_ratio = total_profit / total_loss

    bench = benchmark_close.reindex(pv.index).ffill()
    bench_nav   = bench / bench.iloc[0]
    bench_total = bench_nav.iloc[-1] - 1.0
    bench_ann   = (1 + bench_total) ** (365 / n_days) - 1.0

    # 年化波动率
    ann_vol = daily_ret.std() * np.sqrt(252) if len(daily_ret) > 0 else 0.0

    # 总手续费
    total_commission = trades_df["commission"].sum() if not trades_df.empty else 0.0

    rebalance_days = 0
    avg_weekly_rebalances = 0.0
    max_weekly_rebalances = 0
    if not trades_df.empty:
        trade_days = pd.to_datetime(trades_df["date"]).dt.normalize().drop_duplicates()
        rebalance_days = int(len(trade_days))
        trade_day_index = pd.DatetimeIndex(trade_days)
        weekly_rebalances = pd.Series(1, index=trade_day_index).groupby(trade_day_index.to_period("W-FRI")).size()
        if not weekly_rebalances.empty:
            avg_weekly_rebalances = float(weekly_rebalances.mean())
            max_weekly_rebalances = int(weekly_rebalances.max())

    m = {
        "total_return":     round(total_return * 100, 2),
        "annual_return":    round(annual_return * 100, 2),
        "max_drawdown":     round(max_drawdown * 100, 2),
        "sharpe_ratio":     round(sharpe, 3),
        "sortino_ratio":    round(sortino, 3),
        "calmar_ratio":     round(calmar, 3),
        "total_trades":     total_trades,
        "rebalance_days":   rebalance_days,
        "avg_weekly_rebalances": round(avg_weekly_rebalances, 2),
        "max_weekly_rebalances": max_weekly_rebalances,
        "win_rate":         round(win_rate * 100, 2),
        "profit_loss_ratio": round(profit_loss_ratio, 3),
        "annual_volatility": round(ann_vol * 100, 2),
        "avg_daily_return": round(float(daily_ret.mean() * 100), 4) if len(daily_ret) > 0 else 0.0,
        "latest_daily_return": round(float(portfolio_df["daily_return"].iloc[-1] * 100), 4) if "daily_return" in portfolio_df.columns and not portfolio_df.empty else 0.0,
        "max_dd_duration":  dd_duration,
        "initial_capital":  P.INITIAL_CAPITAL,
        "final_value":      round(pv.iloc[-1], 2),
        "benchmark_annual": round(bench_ann * 100, 2),
        "total_commission": round(total_commission, 2),
        "backtest_start":   str(pv.index[0].date()),
        "backtest_end":     str(pv.index[-1].date()),
    }
    logger.info("=" * 60)
    logger.info("  绩效摘要（进攻型多策略融合）")
    logger.info("=" * 60)
    for k, v in m.items():
        logger.info("  %-25s %s", k, v)
    logger.info("=" * 60)
    return m


# ──────────────────────────────────────────────────────────────────────────────
# Walk-Forward Validation
# ──────────────────────────────────────────────────────────────────────────────

def walk_forward_validation(price_qfq: pd.DataFrame, volume: pd.DataFrame,
                             amount: pd.DataFrame | None = None,
                             n_splits: int = 5) -> pd.DataFrame:
    logger.info("开始 Walk-Forward Validation (%d 折)", n_splits)
    _, _, bdays = resolve_backtest_window(price_qfq)
    fold  = len(bdays) // n_splits
    bench_close = price_qfq[P.MARKET_FILTER_SYMBOL] if P.MARKET_FILTER_SYMBOL in price_qfq.columns else price_qfq.iloc[:, 0]

    all_tw, all_meta = generate_signals(price_qfq, volume, amount)

    results = []
    orig_s, orig_e = P.BACKTEST_START, P.BACKTEST_END

    for i in range(1, n_splits):
        te = min(i * fold, len(bdays) - 1)
        oe = min((i + 1) * fold, len(bdays) - 1)
        if oe <= te:
            continue
        train_s = str(bdays[0].date())
        train_e = str(bdays[te].date())
        test_s  = str(bdays[te + 1].date()) if te + 1 < len(bdays) else None
        test_e  = str(bdays[oe].date())
        if not test_s:
            continue

        for fold_name, fs, fe in [("训练期", train_s, train_e), ("测试期", test_s, test_e)]:
            try:
                P.BACKTEST_START = fs
                P.BACKTEST_END   = fe
                tw_fold = all_tw.loc[fs:fe]
                meta_fold = all_meta.loc[fs:fe] if all_meta is not None else None
                pf, tr, _ = run_backtest(tw_fold, price_qfq, meta_fold, start=fs, end=fe)
                m = compute_metrics(pf, tr, bench_close)
                results.append({
                    "折叠": i, "类型": fold_name,
                    "开始": fs, "结束": fe,
                    "年化收益%": m["annual_return"],
                    "最大回撤%": m["max_drawdown"],
                    "夏普比率":  m["sharpe_ratio"],
                })
            except Exception as ex:
                logger.warning("WFV 折叠 %d %s 失败: %s", i, fold_name, ex)

    P.BACKTEST_START = orig_s
    P.BACKTEST_END   = orig_e

    df = pd.DataFrame(results)
    if not df.empty:
        logger.info("\n%s", df.to_string(index=False))
        df.to_csv(RESULTS_DIR / "walk_forward_results.csv", index=False, encoding="utf-8-sig")
        type_col = df.columns[1]
        annual_col = df.columns[4]
        drawdown_col = df.columns[5]
        sharpe_col = df.columns[6]
        test_df = df[df[type_col].astype(str).str.contains("测试")].copy()
        if not test_df.empty:
            summary = {
                "test_fold_count": int(len(test_df)),
                "avg_test_annual_return": round(float(test_df[annual_col].mean()), 2),
                "median_test_annual_return": round(float(test_df[annual_col].median()), 2),
                "avg_test_max_drawdown": round(float(test_df[drawdown_col].mean()), 2),
                "worst_test_max_drawdown": round(float(test_df[drawdown_col].min()), 2),
                "avg_test_sharpe": round(float(test_df[sharpe_col].mean()), 3),
                "positive_test_ratio": round(float((test_df[annual_col] > 0).mean() * 100), 2),
            }
            with open(RESULTS_DIR / "walk_forward_summary.json", "w", encoding="utf-8") as f:
                json.dump(summary, f, ensure_ascii=False, indent=2)
    return df


# ──────────────────────────────────────────────────────────────────────────────
# 主程序
# ──────────────────────────────────────────────────────────────────────────────

def main(run_wfv: bool = False):
    print("=" * 60)
    print("  量化工作流 v2: 进攻型多策略融合回测引擎")
    print("=" * 60)

    logger.info("加载前复权价格矩阵...")
    price_qfq = load_price_matrix(QFQ_DIR, "close")
    logger.info("前复权数据: %s, 时段 %s ~ %s",
                price_qfq.shape,
                str(price_qfq.index[0].date()),
                str(price_qfq.index[-1].date()))

    logger.info("加载成交量数据...")
    volume = load_volume_matrix(QFQ_DIR)
    logger.info("成交量数据: %s", "OK" if not volume.empty else "空")

    logger.info("加载成交额数据...")
    amount = load_amount_matrix(QFQ_DIR)
    logger.info("成交额数据: %s", "OK" if not amount.empty else "空")

    logger.info("生成多策略融合信号...")
    target_weights, meta_df = generate_signals(price_qfq, volume, amount)

    logger.info("执行回测...")
    portfolio_df, trades_df, weights_df = run_backtest(target_weights, price_qfq, meta_df)

    bench_close = price_qfq[P.MARKET_FILTER_SYMBOL] if P.MARKET_FILTER_SYMBOL in price_qfq.columns else price_qfq.iloc[:, 0]
    metrics = compute_metrics(portfolio_df, trades_df, bench_close)

    # 保存结果
    for h in list(logger.handlers):
        h.close()
    logger.handlers.clear()

    portfolio_df.to_csv(RESULTS_DIR / "portfolio.csv", encoding="utf-8-sig")
    if not trades_df.empty:
        trades_df.to_csv(RESULTS_DIR / "trades.csv", index=False, encoding="utf-8-sig")
    if not weights_df.empty:
        weights_df.to_csv(RESULTS_DIR / "weights.csv", encoding="utf-8-sig")
    with open(RESULTS_DIR / "metrics.json", "w", encoding="utf-8") as f:
        json.dump(metrics, f, ensure_ascii=False, indent=2)

    bench_nav = bench_close.reindex(portfolio_df.index).ffill()
    bench_nav = bench_nav / bench_nav.iloc[0]
    bench_nav.to_csv(RESULTS_DIR / "benchmark_nav.csv", header=["nav"], encoding="utf-8-sig")

    # 保存信号元数据
    if meta_df is not None:
        meta_df.to_csv(RESULTS_DIR / "signal_meta.csv", encoding="utf-8-sig")

    # 保存每日目标权重（供 step4_daily_signal.py 使用）
    target_weights.to_csv(RESULTS_DIR / "target_weights.csv", encoding="utf-8-sig")
    logger.info("每日目标权重已保存: %s", RESULTS_DIR / "target_weights.csv")

    logger.info("回测完成！结果保存在 %s", RESULTS_DIR)

    if run_wfv:
        walk_forward_validation(price_qfq, volume, amount)

    return portfolio_df, trades_df, metrics, target_weights


if __name__ == "__main__":
    run_wfv = "--wfv" in sys.argv
    main(run_wfv=run_wfv)
    print("\nStep 2 完成！")
    print("下一步: streamlit run step3_dashboard.py")
