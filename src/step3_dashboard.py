"""
Step 3: Streamlit 前端仪表盘（v3 多袖口轮动版）
运行: streamlit run step3_dashboard.py
"""

# -*- coding: utf-8 -*-
import argparse
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st


def parse_launch_args():
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--workspace-dir", default="")
    parser.add_argument("--workspace-fingerprint", default="")
    args, _ = parser.parse_known_args(sys.argv[1:])
    return args


def build_workspace_fingerprint(path: Path) -> str:
    return hashlib.sha1(str(path.resolve()).encode("utf-8")).hexdigest()[:12]

st.set_page_config(
    page_title="ETF多袖口轮动 v3 | 量化回测仪表盘",
    page_icon="🚀",
    layout="wide",
    initial_sidebar_state="expanded",
)

COLOR_STRATEGY = "#E84747"
COLOR_BENCHMARK = "#4B8BBE"
COLOR_DRAWDOWN = "#F39C12"
COLOR_POSITIVE = "#E84747"
COLOR_NEGATIVE = "#2EBB77"

SCRIPT_DIR = Path(__file__).resolve().parent
BASE_DIR = SCRIPT_DIR.parent if SCRIPT_DIR.name == "src" else SCRIPT_DIR
RESULTS_DIR = BASE_DIR / "results"
LAUNCH_ARGS = parse_launch_args()
LAUNCH_WORKSPACE_DIR = Path(LAUNCH_ARGS.workspace_dir).resolve() if LAUNCH_ARGS.workspace_dir else BASE_DIR
LAUNCH_WORKSPACE_FINGERPRINT = (
    LAUNCH_ARGS.workspace_fingerprint.strip() or build_workspace_fingerprint(LAUNCH_WORKSPACE_DIR)
)

PORTFOLIO_PATH = RESULTS_DIR / "portfolio.csv"
TRADES_PATH = RESULTS_DIR / "trades.csv"
METRICS_PATH = RESULTS_DIR / "metrics.json"
BENCHMARK_PATH = RESULTS_DIR / "benchmark_nav.csv"
WEIGHTS_PATH = RESULTS_DIR / "weights.csv"
WFV_PATH = RESULTS_DIR / "walk_forward_results.csv"
SIGNAL_META_PATH = RESULTS_DIR / "signal_meta.csv"
LAST_SIGNAL_PATH = RESULTS_DIR / "last_signal.json"

ETF_NAMES = {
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
    "512890": "红利低波ETF",
    "513530": "港股通红利ETF",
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
    "159227": "航空航天ETF",
    "518880": "黄金ETF",
    "159980": "大成有色金属期货ETF",
    "161129": "原油LOF",
    "159981": "能源化工ETF",
    "159985": "豆粕ETF",
    "511090": "30年国债ETF",
    "511260": "十年国债ETF",
    "511220": "城投债ETF",
    "511010": "国债ETF",
    "511880": "银华日利",
    "511990": "华宝添益",
    "159001": "货币ETF",
}

ETF_CATEGORY = {
    "510330": "A股宽基",
    "510500": "A股宽基",
    "159845": "A股宽基",
    "588000": "成长科技",
    "159915": "成长科技",
    "159949": "成长科技",
    "588080": "半导体",
    "159562": "黄金",
    "159309": "油气资源",
    "512660": "军工",
    "159992": "创新药",
    "159825": "农业",
    "515790": "新能源",
    "516160": "新能源",
    "159755": "新能源",
    "516020": "周期制造",
    "515220": "价值行业",
    "512800": "价值行业",
    "515880": "价值行业",
    "512400": "价值行业",
    "515210": "价值行业",
    "512480": "半导体",
    "159869": "传媒游戏",
    "512000": "券商",
    "159934": "黄金",
    "510880": "红利",
    "512890": "红利低波",
    "513530": "港股",
    "513650": "美股",
    "513300": "美股",
    "513100": "美股",
    "159511": "港股",
    "513060": "港股",
    "164824": "印度",
    "513030": "欧洲",
    "513080": "欧洲",
    "513880": "日本",
    "513310": "高波动卫星",
    "520830": "高波动卫星",
    "159227": "高波动卫星",
    "518880": "黄金",
    "159980": "商品",
    "161129": "商品",
    "159981": "商品",
    "159985": "商品",
    "511090": "债券防守",
    "511260": "债券防守",
    "511220": "债券防守",
    "511010": "债券防守",
    "511880": "现金管理",
    "511990": "现金管理",
    "159001": "现金管理",
}

CATEGORY_COLORS = {
    "A股宽基": "#4B8BBE",
    "成长科技": "#6C5CE7",
    "半导体": "#8E44AD",
    "黄金": "#D4A017",
    "油气资源": "#F39C12",
    "军工": "#E74C3C",
    "创新药": "#1ABC9C",
    "农业": "#7DCEA0",
    "新能源": "#45B7D1",
    "周期制造": "#AF7AC5",
    "价值行业": "#2E8B57",
    "传媒游戏": "#DDA0DD",
    "券商": "#5DADE2",
    "红利": "#C0392B",
    "红利低波": "#CD6155",
    "港股": "#16A085",
    "美股": "#48C9B0",
    "印度": "#F5B041",
    "欧洲": "#5DADE2",
    "日本": "#85C1E9",
    "高波动卫星": "#AF601A",
    "商品": "#A3A847",
    "债券防守": "#AAB7B8",
    "现金管理": "#D5DBDB",
}

SUB_STRATEGY_WEIGHTS = {
    "多周期动量": "20%",
    "趋势突破": "25%",
    "相对强度": "20%",
    "动量加速": "15%",
    "量价确认": "20%",
}

IMPORTANT_RESULT_FILES = [
    ("portfolio.csv", PORTFOLIO_PATH),
    ("benchmark_nav.csv", BENCHMARK_PATH),
    ("metrics.json", METRICS_PATH),
    ("trades.csv", TRADES_PATH),
    ("weights.csv", WEIGHTS_PATH),
    ("signal_meta.csv", SIGNAL_META_PATH),
    ("walk_forward_results.csv", WFV_PATH),
    ("last_signal.json", LAST_SIGNAL_PATH),
]


def get_data_signature():
    paths = [
        PORTFOLIO_PATH,
        TRADES_PATH,
        METRICS_PATH,
        BENCHMARK_PATH,
        WEIGHTS_PATH,
        WFV_PATH,
        SIGNAL_META_PATH,
        LAST_SIGNAL_PATH,
    ]
    return tuple(path.stat().st_mtime_ns if path.exists() else 0 for path in paths)


def get_data_signature_hash(data_signature) -> str:
    payload = "|".join(str(item) for item in data_signature)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]


def format_file_mtime(path: Path) -> str:
    if not path.exists():
        return "missing"
    return datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")


def build_results_freshness_df() -> pd.DataFrame:
    records = []
    for label, path in IMPORTANT_RESULT_FILES:
        records.append(
            {
                "文件": label,
                "状态": "存在" if path.exists() else "缺失",
                "更新时间": format_file_mtime(path),
                "绝对路径": str(path.resolve()),
            }
        )
    return pd.DataFrame(records)


def get_latest_results_update() -> str:
    mtimes = [path.stat().st_mtime for _, path in IMPORTANT_RESULT_FILES if path.exists()]
    if not mtimes:
        return "missing"
    return datetime.fromtimestamp(max(mtimes)).strftime("%Y-%m-%d %H:%M:%S")


def render_data_freshness(last_signal: dict, data_signature) -> None:
    expected_workspace_dir = BASE_DIR.resolve()
    expected_workspace_fingerprint = build_workspace_fingerprint(expected_workspace_dir)
    signal_date = last_signal.get("signal_date", "missing") if isinstance(last_signal, dict) else "missing"
    exec_date = last_signal.get("exec_date", "missing") if isinstance(last_signal, dict) else "missing"

    with st.expander("🩺 数据新鲜度诊断", expanded=True):
        if (
            LAUNCH_WORKSPACE_DIR != expected_workspace_dir
            or LAUNCH_WORKSPACE_FINGERPRINT != expected_workspace_fingerprint
        ):
            st.warning(
                "当前看板启动参数与本项目路径不一致，建议通过当前项目的 run_all.py 重新启动，以免看到错误工作区的数据。"
            )

        left_col, right_col = st.columns(2)

        with left_col:
            st.markdown(f"**当前工作目录**  \n`{Path.cwd()}`")
            st.markdown(f"**看板脚本目录**  \n`{expected_workspace_dir}`")
            st.markdown(f"**results 目录**  \n`{RESULTS_DIR.resolve()}`")
            st.markdown(f"**启动工作区指纹**  \n`{LAUNCH_WORKSPACE_FINGERPRINT}`")

        with right_col:
            st.markdown(f"**last_signal.signal_date**  \n`{signal_date}`")
            st.markdown(f"**last_signal.exec_date**  \n`{exec_date}`")
            st.markdown(f"**last_signal.json 更新时间**  \n`{format_file_mtime(LAST_SIGNAL_PATH)}`")
            st.markdown(f"**主要 results 最新更新时间**  \n`{get_latest_results_update()}`")
            st.markdown(f"**数据签名**  \n`{get_data_signature_hash(data_signature)}`")

        st.dataframe(build_results_freshness_df(), width="stretch", hide_index=True)


@st.cache_data(show_spinner=False)
def load_data(_data_signature):
    errors = []

    if PORTFOLIO_PATH.exists():
        portfolio = pd.read_csv(PORTFOLIO_PATH, index_col=0, parse_dates=True, encoding="utf-8-sig")
    else:
        errors.append(f"找不到 {PORTFOLIO_PATH}，请先运行 step2_backtest.py")
        portfolio = None

    if BENCHMARK_PATH.exists():
        benchmark = pd.read_csv(BENCHMARK_PATH, index_col=0, parse_dates=True, encoding="utf-8-sig")
        benchmark.columns = ["nav"]
    else:
        benchmark = None

    if METRICS_PATH.exists():
        with open(METRICS_PATH, encoding="utf-8") as f:
            metrics = json.load(f)
    else:
        errors.append(f"找不到 {METRICS_PATH}")
        metrics = {}

    trades = pd.read_csv(TRADES_PATH, parse_dates=["date"], encoding="utf-8-sig") if TRADES_PATH.exists() else pd.DataFrame()
    wfv_df = pd.read_csv(WFV_PATH, encoding="utf-8-sig") if WFV_PATH.exists() else pd.DataFrame()
    weights = pd.read_csv(WEIGHTS_PATH, index_col=0, parse_dates=True, encoding="utf-8-sig") if WEIGHTS_PATH.exists() else pd.DataFrame()
    signal_meta = pd.read_csv(SIGNAL_META_PATH, index_col=0, parse_dates=True, encoding="utf-8-sig") if SIGNAL_META_PATH.exists() else pd.DataFrame()
    if LAST_SIGNAL_PATH.exists():
        try:
            with open(LAST_SIGNAL_PATH, encoding="utf-8") as f:
                last_signal = json.load(f)
        except Exception as e:
            errors.append(f"读取最新日信号失败: {e}")
            last_signal = {}
    else:
        last_signal = {}
    return portfolio, benchmark, metrics, trades, wfv_df, weights, signal_meta, last_signal, errors


def compute_nav(portfolio: pd.DataFrame, initial_capital: float) -> pd.Series:
    return portfolio["total_value"] / initial_capital


def compute_drawdown(nav: pd.Series) -> pd.Series:
    return (nav - nav.cummax()) / nav.cummax()


def compute_monthly_returns(nav: pd.Series) -> pd.DataFrame:
    monthly = nav.resample("ME").last().pct_change().dropna() * 100
    df = monthly.to_frame("收益率")
    df["年份"] = df.index.year
    df["月份"] = df.index.month
    pivot = df.pivot(index="年份", columns="月份", values="收益率")
    month_names = ["1月", "2月", "3月", "4月", "5月", "6月", "7月", "8月", "9月", "10月", "11月", "12月"]
    pivot.columns = [month_names[c - 1] for c in pivot.columns]
    return pivot


def compute_yearly_returns(nav: pd.Series) -> pd.DataFrame:
    yearly = nav.resample("YE").last().pct_change().dropna() * 100
    if yearly.empty:
        return pd.DataFrame(columns=["年份", "年度收益率"])
    return pd.DataFrame(
        {
            "年份": yearly.index.year.astype(str),
            "年度收益率": yearly.round(2).values,
        }
    )


def fmt_pct(v, digits=2):
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return "—"
    return f"{v:+.{digits}f}%"


def fmt_num(v, digits=3):
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return "—"
    return f"{v:.{digits}f}"


def fmt_cny(v):
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return "—"
    return f"¥{v:,.0f}"


def latest_weight_table(weights: pd.DataFrame) -> pd.DataFrame:
    if weights.empty:
        return pd.DataFrame(columns=["基金代码", "基金名称", "分类", "权重"])
    latest = weights.iloc[-1].copy()
    rows = []
    for code, value in latest.items():
        if code == "cash_pct" or value <= 0:
            continue
        rows.append(
            {
                "基金代码": code,
                "基金名称": ETF_NAMES.get(code, code),
                "分类": ETF_CATEGORY.get(code, "其他"),
                "权重": round(float(value), 2),
            }
        )
    table = pd.DataFrame(rows).sort_values("权重", ascending=False)
    return table


def latest_signal_weight_table(last_signal: dict, weights: pd.DataFrame) -> pd.DataFrame:
    target_weights = last_signal.get("target_weights", {}) if isinstance(last_signal, dict) else {}
    rows = []
    for code, value in target_weights.items():
        try:
            weight_pct = float(value) * 100
        except (TypeError, ValueError):
            continue
        if weight_pct <= 0:
            continue
        rows.append(
            {
                "基金代码": code,
                "基金名称": ETF_NAMES.get(code, code),
                "分类": ETF_CATEGORY.get(code, "其他"),
                "权重": round(weight_pct, 2),
            }
        )
    if rows:
        return pd.DataFrame(rows).sort_values("权重", ascending=False)
    return latest_weight_table(weights)


def latest_signal_snapshot(signal_meta: pd.DataFrame, last_signal: dict) -> dict:
    signal_date = ""
    exec_date = ""
    changes = []
    target_weights = {}

    if isinstance(last_signal, dict):
        signal_date = str(last_signal.get("signal_date", "") or "")
        exec_date = str(last_signal.get("exec_date", "") or "")
        changes = last_signal.get("changes", []) or []
        target_weights = last_signal.get("target_weights", {}) or {}

    latest = None
    if not signal_meta.empty:
        if signal_date:
            signal_ts = pd.to_datetime(signal_date, errors="coerce")
            if pd.notna(signal_ts):
                matched = signal_meta.loc[signal_meta.index == signal_ts]
                if not matched.empty:
                    latest = matched.iloc[-1]
        if latest is None:
            latest = signal_meta.iloc[-1]
            if not signal_date:
                signal_date = signal_meta.index[-1].strftime("%Y-%m-%d")

    if latest is None and not signal_date and not changes and not target_weights:
        return {}

    if latest is not None:
        market_status = "震荡/收缩" if bool(latest.get("_is_choppy", False)) else ("风险打开" if bool(latest.get("_is_bull", False)) else "风险中性")
        avg_score = latest.get("_avg_score")
        breadth = latest.get("_breadth")
        attack_budget = latest.get("_attack_budget")
        rebalance_signal = "是" if int(latest.get("_rebalance_signal", 0)) == 1 else "否"
        turnover = latest.get("_rebalance_turnover")
    else:
        market_status = "—"
        avg_score = None
        breadth = None
        attack_budget = None
        rebalance_signal = "是" if changes else "否"
        turnover = None

    return {
        "signal_date": signal_date or "—",
        "exec_date": exec_date or "—",
        "market_status": market_status,
        "avg_score": avg_score,
        "breadth": breadth,
        "attack_budget": attack_budget,
        "rebalance_signal": rebalance_signal,
        "turnover": turnover,
        "change_count": len(changes),
    }


def build_weight_area_chart(weights: pd.DataFrame) -> go.Figure:
    display = weights.iloc[-90:] if len(weights) > 90 else weights
    fig = go.Figure()
    if display.empty:
        return fig
    cols = [c for c in display.columns if c in ETF_NAMES and display[c].max() > 0]
    for col in cols:
        category = ETF_CATEGORY.get(col, "其他")
        fig.add_trace(
            go.Scatter(
                x=display.index,
                y=display[col],
                name=ETF_NAMES.get(col, col),
                stackgroup="one",
                line=dict(width=0),
                fillcolor=CATEGORY_COLORS.get(category, "#CCCCCC"),
                hovertemplate=f"{ETF_NAMES.get(col, col)}: %{{y:.2f}}%<extra></extra>",
            )
        )
    if "cash_pct" in display.columns:
        fig.add_trace(
            go.Scatter(
                x=display.index,
                y=display["cash_pct"],
                name="现金",
                stackgroup="one",
                line=dict(width=0),
                fillcolor="#EFEFEF",
                hovertemplate="现金: %{y:.2f}%<extra></extra>",
            )
        )
    fig.update_layout(
        height=380,
        hovermode="x unified",
        plot_bgcolor="white",
        paper_bgcolor="white",
        yaxis=dict(title="权重(%)", range=[0, 105], gridcolor="#F0F0F0"),
        xaxis=dict(gridcolor="#F0F0F0"),
        legend=dict(orientation="h", y=1.02, font=dict(size=10)),
        margin=dict(l=40, r=20, t=10, b=20),
    )
    return fig


def main():
    data_signature = get_data_signature()
    portfolio, benchmark, metrics, trades, wfv_df, weights, signal_meta, last_signal, errors = load_data(data_signature)
    for err in errors:
        st.error(f"⚠️ {err}")
    if portfolio is None:
        st.stop()

    initial_capital = metrics.get("initial_capital", 200_000)
    nav = compute_nav(portfolio, initial_capital)
    drawdown = compute_drawdown(nav)
    bench_nav = benchmark["nav"].reindex(nav.index).ffill() if benchmark is not None else None
    latest_weights = latest_signal_weight_table(last_signal, weights)
    latest_signal = latest_signal_snapshot(signal_meta, last_signal)
    monthly_returns = compute_monthly_returns(nav)
    yearly_returns = compute_yearly_returns(nav)

    with st.sidebar:
        st.title("🚀 ETF多袖口轮动 v3")
        st.caption("52只基金池 · 5因子打分 · 红利/行业 fallback · 震荡市过滤")
        st.markdown("---")
        st.markdown(
            """
**当前结构**
- 核心池：A股宽基、成长科技、行业主线、红利资产
- 卫星池：中韩半导体、沙特、航空航天等高弹性资产
- 商品池：黄金、有色期货、原油、能源化工、豆粕
- 防守池：国债、城投债、货币ETF

**当前执行口径**
- 日频生成信号，但调仓受阈值和市场状态控制
- 红利袖口与价值行业袖口在弱趋势/震荡市接管部分仓位
- 启用历史长度、成交额、基金规模、同主题上限过滤
- 看板只展示策略回测，不混入雪球组合真实收益
"""
        )
        st.markdown("---")
        if st.button("刷新数据缓存", width="stretch"):
            st.cache_data.clear()
            st.rerun()

    st.title("🚀 ETF多袖口轮动 v3 · 回测仪表盘")
    st.caption(
        f"回测区间：{metrics.get('backtest_start', '')} ~ {metrics.get('backtest_end', '')}  |  "
        f"基金池：{len(ETF_NAMES)} 只  |  "
        f"平均每周调仓：{fmt_num(metrics.get('avg_weekly_rebalances'), 2)} 次  |  "
        f"无风险利率：2%"
    )
    render_data_freshness(last_signal, data_signature)
    st.markdown("---")

    st.subheader("📊 核心绩效指标")
    metric_cols = st.columns(10)
    metric_data = [
        ("总收益率", fmt_pct(metrics.get("total_return"))),
        ("年化收益率", fmt_pct(metrics.get("annual_return"))),
        ("最大回撤", fmt_pct(metrics.get("max_drawdown"))),
        ("夏普比率", fmt_num(metrics.get("sharpe_ratio"))),
        ("索提诺比率", fmt_num(metrics.get("sortino_ratio"))),
        ("卡玛比率", fmt_num(metrics.get("calmar_ratio"))),
        ("年化波动率", fmt_pct(metrics.get("annual_volatility"))),
        ("胜率", fmt_pct(metrics.get("win_rate"))),
        ("盈亏比", fmt_num(metrics.get("profit_loss_ratio"))),
        ("总手续费", fmt_cny(metrics.get("total_commission"))),
    ]
    for col, (label, value) in zip(metric_cols, metric_data):
        col.metric(label, value)

    compare_cols = st.columns(4)
    compare_cols[0].metric("策略终值", fmt_cny(metrics.get("final_value")))
    compare_cols[1].metric("沪深300年化", fmt_pct(metrics.get("benchmark_annual")))
    compare_cols[2].metric(
        "超额年化",
        fmt_pct((metrics.get("annual_return") or 0) - (metrics.get("benchmark_annual") or 0)),
    )
    compare_cols[3].metric("单周最高调仓", f"{int(metrics.get('max_weekly_rebalances', 0))} 次")

    st.markdown("---")
    c1, c2 = st.columns(2)

    with c1:
        st.subheader("📈 策略净值 vs 沪深300")
        fig_nav = go.Figure()
        fig_nav.add_trace(
            go.Scatter(
                x=nav.index,
                y=nav.values,
                name="策略净值",
                line=dict(color=COLOR_STRATEGY, width=2),
                hovertemplate="%{x|%Y-%m-%d}<br>净值: %{y:.4f}<extra></extra>",
            )
        )
        if bench_nav is not None:
            fig_nav.add_trace(
                go.Scatter(
                    x=bench_nav.index,
                    y=bench_nav.values,
                    name="沪深300",
                    line=dict(color=COLOR_BENCHMARK, width=1.5, dash="dash"),
                    hovertemplate="%{x|%Y-%m-%d}<br>基准: %{y:.4f}<extra></extra>",
                )
            )
        fig_nav.add_hline(y=1.0, line_dash="dot", line_color="gray", opacity=0.5)
        fig_nav.update_layout(
            height=420,
            hovermode="x unified",
            plot_bgcolor="white",
            paper_bgcolor="white",
            legend=dict(orientation="h", y=1.02),
            yaxis=dict(gridcolor="#F0F0F0"),
            xaxis=dict(gridcolor="#F0F0F0"),
            margin=dict(l=40, r=20, t=10, b=20),
        )
        st.plotly_chart(fig_nav, width="stretch")

    with c2:
        st.subheader("📉 回撤曲线")
        fig_dd = go.Figure()
        fig_dd.add_trace(
            go.Scatter(
                x=drawdown.index,
                y=drawdown.values * 100,
                fill="tozeroy",
                line=dict(color=COLOR_DRAWDOWN, width=1.5),
                name="回撤",
                hovertemplate="%{x|%Y-%m-%d}<br>回撤: %{y:.2f}%<extra></extra>",
            )
        )
        fig_dd.update_layout(
            height=420,
            hovermode="x unified",
            plot_bgcolor="white",
            paper_bgcolor="white",
            yaxis=dict(title="回撤(%)", gridcolor="#F0F0F0"),
            xaxis=dict(gridcolor="#F0F0F0"),
            margin=dict(l=40, r=20, t=10, b=20),
        )
        st.plotly_chart(fig_dd, width="stretch")

    st.markdown("---")
    h1, h2 = st.columns([1, 2])

    with h1:
        st.subheader("🧭 最新目标持仓")
        if latest_weights.empty:
            st.info("暂无最新持仓权重。")
        else:
            display_table = latest_weights.copy()
            weight_col = display_table.columns[-1]
            display_table[weight_col] = display_table[weight_col].map(lambda x: f"{x:.2f}%")
            st.dataframe(display_table, width="stretch", hide_index=True)

        st.subheader("📡 最新信号状态")
        if latest_signal:
            signal_df = pd.DataFrame(
                {
                    "项目": ["信号日", "执行日", "风险状态", "平均得分", "市场广度", "进攻预算", "当日是否调仓", "当日调仓换手", "调仓条数"],
                    "值": [
                        latest_signal["signal_date"],
                        latest_signal["exec_date"],
                        latest_signal["market_status"],
                        fmt_num(latest_signal["avg_score"], 3),
                        fmt_pct(latest_signal["breadth"], 2),
                        fmt_pct(latest_signal["attack_budget"], 2),
                        latest_signal["rebalance_signal"],
                        fmt_pct(latest_signal["turnover"], 2),
                        latest_signal["change_count"],
                    ],
                }
            )
            st.dataframe(signal_df, width="stretch", hide_index=True)
        else:
            st.info("暂无最新信号状态。")

    with h2:
        st.subheader("📦 近90日持仓权重变化")
        st.plotly_chart(build_weight_area_chart(weights), width="stretch")

    st.markdown("---")
    overview_col, detail_col = st.columns([1.3, 1])

    with overview_col:
        with st.expander("📆 收益分布视图", expanded=True):
            tab_month, tab_year = st.tabs(["月度收益", "年度收益"])

            with tab_month:
                if not monthly_returns.empty:
                    fig_month = px.imshow(
                        monthly_returns.fillna(0),
                        text_auto=".1f",
                        aspect="auto",
                        color_continuous_scale="RdYlGn",
                        labels=dict(color="月收益%"),
                    )
                    fig_month.update_layout(height=380, margin=dict(l=20, r=20, t=20, b=20))
                    st.plotly_chart(fig_month, width="stretch")
                else:
                    st.info("暂无足够数据生成月度收益图。")

            with tab_year:
                year_left, year_right = st.columns([1.3, 0.9])
                with year_left:
                    if not yearly_returns.empty:
                        year_plot_df = yearly_returns.copy()
                        year_plot_df["颜色"] = np.where(year_plot_df["年度收益率"] >= 0, "正收益", "负收益")
                        fig_year = px.bar(
                            year_plot_df,
                            x="年份",
                            y="年度收益率",
                            color="颜色",
                            text="年度收益率",
                            color_discrete_map={"正收益": COLOR_POSITIVE, "负收益": COLOR_NEGATIVE},
                        )
                        fig_year.update_traces(texttemplate="%{text:.2f}%", textposition="outside")
                        fig_year.update_layout(
                            height=340,
                            showlegend=False,
                            plot_bgcolor="white",
                            paper_bgcolor="white",
                            yaxis=dict(title="年度收益率(%)", gridcolor="#F0F0F0"),
                            xaxis=dict(gridcolor="#F0F0F0"),
                            margin=dict(l=40, r=20, t=10, b=20),
                        )
                        st.plotly_chart(fig_year, width="stretch")
                    else:
                        st.info("暂无足够数据生成年度收益图。")

                with year_right:
                    st.caption("年度收益明细")
                    if not yearly_returns.empty:
                        year_table = yearly_returns.copy()
                        year_table["年度收益率"] = year_table["年度收益率"].map(lambda x: f"{x:+.2f}%")
                        st.dataframe(year_table, width="stretch", hide_index=True)
                    else:
                        st.info("暂无年度收益明细。")

    with detail_col:
        st.subheader("📘 当前策略快照")
        factor_df = pd.DataFrame(
            {
                "子策略": list(SUB_STRATEGY_WEIGHTS.keys()),
                "权重": list(SUB_STRATEGY_WEIGHTS.values()),
            }
        )
        st.dataframe(factor_df, width="stretch", hide_index=True)

        sleeve_df = pd.DataFrame(
            {
                "模块": ["核心池", "红利袖口", "行业 fallback", "商品池", "卫星池", "防守/货币"],
                "说明": [
                    "A股宽基、成长科技、主线行业、核心海外Beta",
                    "红利ETF、红利低波ETF，在弱趋势与震荡市提升权重",
                    "煤炭、银行、通信、有色、钢铁承接震荡市",
                    "黄金、有色期货、原油、能源化工、豆粕",
                    "中韩半导体、沙特、航空航天等高弹性资产",
                    "国债、城投债、货币ETF用于回撤控制和现金管理",
                ],
            }
        )
        st.dataframe(sleeve_df, width="stretch", hide_index=True)

    st.markdown("---")
    st.subheader("🧾 最近交易记录")
    if trades.empty:
        st.info("暂无交易记录。")
    else:
        trades_view = trades.sort_values("date", ascending=False).head(40).copy()
        trades_view["symbol"] = trades_view["symbol"].astype(str)
        trades_view["基金名称"] = trades_view["name"].fillna(trades_view["symbol"].map(ETF_NAMES))
        trades_view["方向"] = trades_view["direction"]
        trades_view["执行价"] = trades_view["exec_price"].round(4)
        trades_view["成交额"] = trades_view["amount"].round(2)
        trades_view["手续费"] = trades_view["commission"].round(2)
        trades_view = trades_view[
            ["date", "signal_date", "symbol", "基金名称", "方向", "执行价", "shares", "成交额", "手续费"]
        ].rename(columns={"date": "交易日", "signal_date": "信号日", "symbol": "基金代码", "shares": "份额"})
        st.dataframe(trades_view, width="stretch", hide_index=True)

    st.markdown("---")
    with st.expander("🧪 Walk-Forward Validation（防过拟合验证）", expanded=False):
        if not wfv_df.empty:
            wfv_plot = px.bar(
                wfv_df,
                x="折叠",
                y="年化收益%",
                color="类型",
                barmode="group",
                color_discrete_map={"训练期": COLOR_BENCHMARK, "测试期": COLOR_STRATEGY},
                title="各折叠训练期 vs 测试期年化收益",
            )
            st.plotly_chart(wfv_plot, width="stretch")

            summary_cols = st.columns(4)
            if (RESULTS_DIR / "walk_forward_summary.json").exists():
                with open(RESULTS_DIR / "walk_forward_summary.json", encoding="utf-8") as f:
                    wfv_summary = json.load(f)
                summary_cols[0].metric("测试折数", int(wfv_summary.get("test_fold_count", 0)))
                summary_cols[1].metric("测试期平均年化", fmt_pct(wfv_summary.get("avg_test_annual_return")))
                summary_cols[2].metric("测试期平均夏普", fmt_num(wfv_summary.get("avg_test_sharpe")))
                summary_cols[3].metric("测试期正收益占比", fmt_pct(wfv_summary.get("positive_test_ratio")))

            st.dataframe(wfv_df, width="stretch", hide_index=True)
        else:
            st.info("运行 `python step2_backtest.py --wfv` 后，这里会显示 Walk-Forward 结果。")

    st.markdown("---")
    st.subheader("⚙️ 当前策略说明")
    p1, p2, p3 = st.columns(3)

    with p1:
        st.markdown(
            f"""
**基础设置**
| 参数 | 当前值 |
|---|---|
| 初始资金 | {fmt_cny(initial_capital)} |
| 双边手续费 | 万分之 0.85 |
| 滑点 | 万分之 1 |
| 信号频率 | 日频生成 |
| 平均每周调仓 | {fmt_num(metrics.get('avg_weekly_rebalances'), 2)} 次 |
| 单周最高调仓 | {int(metrics.get('max_weekly_rebalances', 0))} 次 |
| 基金池规模 | {len(ETF_NAMES)} 只 |
"""
        )

    with p2:
        st.markdown(
            """
**分层与过滤**
| 模块 | 当前逻辑 |
|---|---|
| 核心池 | 主要收益来源，承接A股宽基/成长/行业主线 |
| 红利袖口 | 震荡市与弱趋势阶段提高配置 |
| 行业 fallback | 煤炭/银行/通信/有色/钢铁 |
| 商品池 | 黄金、原油、能化、豆粕等趋势补充 |
| 卫星池 | 高波动高弹性资产，严格限仓 |
| 过滤器 | 历史长度、成交额、基金规模、同类上限 |
"""
        )

    with p3:
        st.markdown(
            """
**风控与验证**
| 项目 | 当前逻辑 |
|---|---|
| 风险状态 | 风险打开 / 中性 / 震荡收缩 |
| 震荡市处理 | 收缩进攻仓位，提高红利与价值行业权重 |
| 防守层 | 债券ETF + 货币ETF |
| 回测口径 | 仅展示策略回测，不混入雪球收益 |
| 夏普口径 | 无风险利率 2% |
| 防过拟合 | Walk-Forward + 分层过滤 + 约束持仓 |
"""
        )

    st.caption("本系统仅供研究和策略跟踪使用，不构成投资建议。")


if __name__ == "__main__":
    main()
