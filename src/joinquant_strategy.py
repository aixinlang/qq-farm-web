# 聚宽双动量ETF轮动策略 - 精确对齐本地 step2_backtest.py V3 引擎
import pandas as pd
import numpy as np
import math


def initialize(context):
    set_benchmark('510330.XSHG')
    set_option('use_real_price', True)
    set_order_cost(OrderCost(close_tax=0, open_commission=0.000085,
        close_commission=0.000085, min_commission=0), type='fund')
    # ===== 资产分类 (对齐本地 v3.2 pool expansion) =====
    g.CAT = {
        "510330.XSHG":"A股宽基", "510500.XSHG":"A股宽基", "159845.XSHE":"A股宽基",
        "588000.XSHG":"成长科技", "159915.XSHE":"成长科技", "159949.XSHE":"成长科技",
        "588080.XSHG":"半导体", "159562.XSHE":"黄金", "159309.XSHE":"油气链",
        "512660.XSHG":"军工", "159992.XSHE":"创新药", "159825.XSHE":"农业股",
        "515790.XSHG":"新能源", "516160.XSHG":"新能源", "512480.XSHG":"半导体",
        "159869.XSHE":"传媒游戏", "512000.XSHG":"券商", "159934.XSHE":"黄金",
        "513650.XSHG":"美股", "513300.XSHG":"美股", "513100.XSHG":"美股",
        "159511.XSHE":"港股", "513060.XSHG":"港股",
        "164824.XSHE":"印度", "513030.XSHG":"欧洲", "513080.XSHG":"欧洲",
        "513880.XSHG":"日本", "513310.XSHG":"半导体", "520830.XSHG":"中东",
        "518880.XSHG":"黄金", "159980.XSHE":"有色商品", "161129.XSHE":"油气链",
        "159981.XSHE":"能化商品", "159985.XSHE":"农产品商品",
        "159755.XSHE":"新能源", "516020.XSHG":"化工周期",
        "515220.XSHG":"煤炭", "512800.XSHG":"银行", "515880.XSHG":"通信",
        "512400.XSHG":"有色", "515210.XSHG":"钢铁",
        "510880.XSHG":"红利", "159227.XSHE":"军工",
    }
    _sat = {"164824.XSHE","513030.XSHG","513080.XSHG","513880.XSHG",
            "513310.XSHG","520830.XSHG","159227.XSHE"}
    _com = {"518880.XSHG","159980.XSHE","161129.XSHE","159981.XSHE","159985.XSHE"}
    g.LAYER = {}
    for c in g.CAT:
        if c in _sat: g.LAYER[c] = "satellite"
        elif c in _com: g.LAYER[c] = "commodity"
        else: g.LAYER[c] = "core"
    g.ATK_POOL = list(g.CAT.keys())
    g.DEF_POOL = ["511260.XSHG"]
    g.CANARY_POOL = ["510330.XSHG","159915.XSHE","513300.XSHG",
                     "159511.XSHE","516160.XSHG","159985.XSHE","510880.XSHG"]
    g.ALL_SYMS = list(set(g.ATK_POOL + g.DEF_POOL + g.CANARY_POOL))
    g.BUCKET_LIM = {
        "A股宽基":2,"成长科技":2,"半导体":2,"新能源":2,"黄金":2,"油气链":2,
        "美股":2,"港股":2,"欧洲":1,"日本":1,"印度":1,"中东":1,"有色商品":1,
        "能化商品":1,"农产品商品":1,"化工周期":1,"煤炭":1,"银行":1,"通信":1,
        "有色":1,"钢铁":1,"红利":1,
    }
    # ===== 因子权重 =====
    g.STRAT_W = {"mom":0.20, "tb":0.25, "rs":0.20, "acc":0.15, "vp":0.20}
    g.MOM_WINDOWS = [5, 10, 20, 40, 60]
    g.MOM_WEIGHTS = [0.10, 0.20, 0.30, 0.20, 0.20]
    # ===== 仓位参数 =====
    g.ATTACK_TEMP = 1.0
    g.ATTACK_MAX_SINGLE = 0.34
    g.CASH_RESERVE = 0.03
    g.CORE_TOP_N = 4; g.DIV_TOP_N = 2; g.FB_TOP_N = 2
    g.COM_TOP_N = 1; g.SAT_TOP_N = 1; g.MAX_PER_CAT = 2
    g.CORE_SHARE = 0.84
    g.DIV_SHARE = 0.06; g.DIV_WEAK_SHARE = 0.18; g.DIV_CHOP_SHARE = 0.30
    g.FB_SHARE = 0.04; g.FB_WEAK_SHARE = 0.10; g.FB_CHOP_SHARE = 0.16
    g.COM_SHARE = 0.12; g.SAT_SHARE = 0.04
    # ===== 金丝雀参数 =====
    g.CANARY_MOM_W = [63, 126, 252]
    g.CANARY_MOM_WT = [0.3, 0.3, 0.4]
    g.CANARY_SKIP = 21; g.CANARY_MA = 200
    g.CANARY_RISK_ON = 0.67; g.CANARY_RISK_MID = 0.50
    # ===== 进攻过滤 =====
    g.MA_FLOOR = 0.95; g.RET20_FLOOR = -0.10; g.RET60_FLOOR = -0.05
    g.FULL_TH = 0.15; g.HALF_TH = 0.00
    g.FULL_RATIO = 1.0; g.HALF_RATIO = 0.95; g.LOW_RATIO = 0.70
    g.BEAR_CAP = 0.90; g.CHOP_CAP = 0.72
    g.CHOP_ER_LOW = 0.22; g.CHOP_ER_MID = 0.38
    g.CHOP_NEUTRAL_RET = 0.03; g.CHOP_WINDOW = 20
    g.MIN_CORE_BREADTH = 0.05; g.MIN_MKT_STRENGTH = 0.10
    g.CORE_MIN_SCORE = 0.0; g.DIV_MIN_SCORE = -0.04; g.FB_MIN_SCORE = -0.04
    g.COM_MIN_SCORE = 0.08; g.SAT_MIN_SCORE = 0.05
    g.DIV_CANARY_TH = 0.30; g.SAT_CANARY_TH = 0.50
    g.COM_BEAR_MULT = 0.50; g.COM_WEAK_MULT = 0.35; g.CHOP_COM_MULT = 0.75
    g.DIV_CATS = ("红利",)
    g.FB_CATS = ("煤炭","银行","通信","有色","钢铁")
    # ===== 换仓控制 =====
    g.TURNOVER_TH = 0.08; g.MIN_REBAL_TO = 0.10
    g.SWITCH_GAP = 0.12; g.EXIT_GAP = 0.05
    g.MIN_HOLD_DAYS = 1
    g.EMG_ATK_RATIO = 0.10; g.EMG_PREV_ATK = 0.25
    g.CHOP_TO_MULT = 1.55; g.CHOP_SW_MULT = 1.35
    # ===== 运行时状态 =====
    g.prev_weights = {}
    g.prev_scores = {}
    g.last_rebal_dt = None
    # 每日运行 (对齐本地: REBALANCE_DAYS_CFG=(0,1,2,3,4) 即每个交易日)
    run_daily(rebalance, time='14:50')

# ===== 因子计算引擎 (精确对齐本地 calc_* 函数) =====
def calc_momentum(price):
    """动量因子：多周期加权收益 / 波动率 (本地: raw_mom / vol)"""
    wt = np.array(g.MOM_WEIGHTS, dtype=float); wt = wt / wt.sum()
    raw = pd.DataFrame(0.0, index=price.index, columns=price.columns)
    for w, ww in zip(g.MOM_WINDOWS, wt):
        raw = raw + price.pct_change(w).fillna(0) * ww
    vol = price.pct_change().rolling(20, min_periods=10).std() * np.sqrt(252)
    return raw / vol.replace(0, np.nan)

def calc_trend_break(price):
    """趋势突破：真实MACD(12,26,9) + 均线多头 + 创新高 (5项加权)"""
    ma10 = price.rolling(10, min_periods=10).mean()
    ma20 = price.rolling(20, min_periods=20).mean()
    ma60 = price.rolling(60, min_periods=60).mean()
    bull = ((ma10 > ma20) & (ma20 > ma60)).astype(float)
    above = (price > ma60).astype(float)
    ema12 = price.ewm(span=12, adjust=False).mean()
    ema26 = price.ewm(span=26, adjust=False).mean()
    dif = ema12 - ema26
    dea = dif.ewm(span=9, adjust=False).mean()
    macd_h = (dif - dea) * 2
    macd_pos = (macd_h > 0).astype(float)
    macd_cross = ((macd_h > 0) & (macd_h.shift(1) <= 0)).astype(float)
    high20 = price.rolling(20, min_periods=10).max()
    new_hi = (price >= high20 * 0.98).astype(float)
    return bull*0.30 + above*0.20 + macd_pos*0.25 + new_hi*0.15 + macd_cross*0.10

def calc_relative_strength(price):
    """相对强度：60日窗口 + RSI超卖/超买修正"""
    ret = price.pct_change(60)
    pool_mean = ret.mean(axis=1)
    rel = ret.sub(pool_mean, axis=0)
    rstd = rel.rolling(60, min_periods=10).std().replace(0, np.nan)
    norm = (rel / rstd).clip(-2, 2) / 2
    delta = price.diff()
    gain = delta.clip(lower=0).rolling(14, min_periods=10).mean()
    loss = (-delta).clip(lower=0).rolling(14, min_periods=10).mean()
    rs = gain / loss.replace(0, np.nan)
    rsi = 100 - 100 / (1 + rs)
    osold = ((rsi < 35) & (norm > 0)).astype(float) * 0.15
    obought = ((rsi > 70) & (norm < 0)).astype(float) * 0.15
    return norm + osold - obought

def calc_accel(price):
    """动量加速：ret5 - ret20 (本地: mom_short - mom_long), z-score归一化"""
    acc = price.pct_change(5) - price.pct_change(20)
    vol = acc.rolling(20, min_periods=10).std().replace(0, np.nan)
    return (acc / vol).clip(-2, 2) / 2

def calc_vp(price, volume):
    """量价配合：放量上涨/缩量上涨(含>0.5下限)/放量下跌 + 3日平滑"""
    ret = price.pct_change()
    vma = volume.rolling(20, min_periods=10).mean().replace(0, np.nan)
    vr = volume / vma
    vu = ((vr > 1.2) & (ret > 0)).astype(float)
    hu = ((vr < 1.0) & (vr > 0.5) & (ret > 0)).astype(float) * 0.5
    vd = ((vr > 1.2) & (ret < 0)).astype(float) * -1.0
    return (vu + hu + vd).rolling(3, min_periods=1).mean()

def calc_skip_mom(price):
    """金丝雀隔月动量 (对齐本地 calc_skip_month_momentum)"""
    wt = np.array(g.CANARY_MOM_WT, dtype=float); wt = wt / wt.sum()
    result = pd.DataFrame(0.0, index=price.index, columns=price.columns)
    for w, ww in zip(g.CANARY_MOM_W, wt):
        result = result + (price.shift(g.CANARY_SKIP) / price.shift(w) - 1.0) * ww
    return result

def calc_er(prices, window):
    """效率比 Efficiency Ratio (对齐本地 calc_efficiency_ratio)"""
    net = prices.diff(window).abs()
    path = prices.diff().abs().rolling(window, min_periods=max(5, window//2)).sum()
    return (net / path.replace(0, np.nan)).clip(0, 1)

# ===== 辅助函数 =====
def sf(v, d=0.0):
    """安全浮点数转换"""
    try:
        f = float(v)
        return d if (np.isnan(f) or np.isinf(f)) else f
    except:
        return d

def clip_normalize(raw_w, budget, max_single):
    """迭代clip归一化 (对齐本地 clip_and_normalize_weights)"""
    pos = {k: max(float(v), 0.0) for k, v in raw_w.items() if float(v) > 0}
    if not pos or budget <= 0: return {}
    wts = {k: v / sum(list(pos.values())) * budget for k, v in pos.items()}
    names = list(wts)
    if len(names) == 1: return {names[0]: budget}
    for _ in range(8):
        adj = False; locked = set()
        for s in names:
            if wts[s] > max_single:
                wts[s] = max_single; locked.add(s); adj = True
        free = [s for s in names if s not in locked]
        lt = sum([wts[s] for s in locked]); rem = max(budget - lt, 0.0)
        if free:
            fr = sum([pos[s] for s in free])
            if fr <= 0:
                for s in free: wts[s] = rem / len(free)
            else:
                for s in free: wts[s] = pos[s] / fr * rem
        if not adj: break
    t = sum(list(wts.values()))
    if t > 0: wts = {k: v/t*budget for k, v in wts.items()}
    return wts

def select_top(candidates, max_n, cat_map, bucket_lim):
    """多样化选股 (对齐本地 select_diversified_top)"""
    picked = []; cc = {}
    for sym, score in candidates:
        cat = cat_map.get(sym, "其他")
        lim = bucket_lim.get(cat, g.MAX_PER_CAT)
        if cc.get(cat, 0) >= lim: continue
        picked.append((sym, score))
        cc[cat] = cc.get(cat, 0) + 1
        if len(picked) >= max_n: break
    return picked

def should_rebalance(prev_w, prop_w, prev_sc, curr_sc, to_th, min_to, sw_gap, ex_gap):
    """智能换仓过滤 (对齐本地 should_rebalance)"""
    all_s = set(list(prev_w.keys()) + list(prop_w.keys()))
    to = sum([abs(prop_w.get(s,0) - prev_w.get(s,0)) for s in all_s])
    if to >= min_to: return True, to
    ph = {s for s, w in prev_w.items() if w > 1e-6}
    nh = {s for s, w in prop_w.items() if w > 1e-6}
    if ph != nh:
        sn = max((curr_sc.get(s,-9.0) for s in nh - ph), default=-9.0)
        wo = min((prev_sc.get(s,9.0) for s in ph), default=9.0)
        if sn - wo >= sw_gap: return True, to
    for s in ph:
        if curr_sc.get(s,-9.0) <= ex_gap and prop_w.get(s,0) < prev_w.get(s,0):
            return True, to
    return to >= to_th, to

def compute_regime(price, valid):
    """计算金丝雀广度 + 大盘牛熊 + 震荡市 (对齐本地V3)"""
    # 金丝雀隔月动量
    skip_mom = calc_skip_mom(price)
    canary_ma_df = price.rolling(g.CANARY_MA, min_periods=max(60, g.CANARY_MA//2)).mean()
    canary_flags = []
    for sym in g.CANARY_POOL:
        if sym not in valid: continue
        cm = sf(skip_mom.iloc[-1].get(sym, np.nan), np.nan)
        cpx = sf(price.iloc[-1].get(sym, np.nan), np.nan)
        cma = sf(canary_ma_df.iloc[-1].get(sym, np.nan), np.nan)
        if np.isnan(cm) or np.isnan(cpx): continue
        trend_ok = np.isnan(cma) or cpx >= cma
        canary_flags.append(cm > 0 and trend_ok)
    canary_brd = float(np.mean(canary_flags)) if canary_flags else 1.0
    # 大盘均线牛熊 (MA10 > MA30 and price > MA30)
    mkt = "510330.XSHG"
    is_bull = True
    if mkt in valid:
        ms = sf(price[mkt].rolling(10).mean().iloc[-1])
        ml = sf(price[mkt].rolling(30).mean().iloc[-1])
        mp = sf(price[mkt].iloc[-1])
        is_bull = ms > ml and mp > ml
    # 震荡市检测 (效率比)
    is_choppy = False
    if mkt in valid:
        mkt_er = sf(calc_er(price[mkt], g.CHOP_WINDOW).iloc[-1])
        mkt_rc = sf(price[mkt].pct_change(g.CHOP_WINDOW).iloc[-1])
        gs = [s for s in g.ATK_POOL if s in valid and g.LAYER.get(s)=="core"
              and g.CAT.get(s) not in g.DIV_CATS and g.CAT.get(s) not in g.FB_CATS]
        if gs:
            cp = price[gs].mean(axis=1)
            cer = sf(calc_er(cp, g.CHOP_WINDOW).iloc[-1])
            crc = sf(cp.pct_change(g.CHOP_WINDOW).iloc[-1])
        else:
            cer = mkt_er; crc = mkt_rc
        low_t = mkt_er <= g.CHOP_ER_LOW and cer <= g.CHOP_ER_LOW
        neut = (mkt_er <= g.CHOP_ER_MID and cer <= g.CHOP_ER_MID
                and abs(mkt_rc) <= g.CHOP_NEUTRAL_RET and abs(crc) <= g.CHOP_NEUTRAL_RET)
        is_choppy = low_t or neut
    return canary_brd, is_bull, is_choppy

# ===== 信号生成与权重分配 =====
def get_target_weights(context, data):
    """信号生成核心，对齐本地 generate_signals 的资产分层与智能仓位调配"""
    valid_symbols = []
    for s in g.ALL_SYMS:
        if not math.isnan(data[s].last_price) and not data[s].paused and not data[s].is_st:
            valid_symbols.append(s)
            
    prices = history(255, '1d', 'close', valid_symbols, df=True)
    volumes = history(60, '1d', 'volume', valid_symbols, df=True)
    if prices.empty: return {}
    
    # 1. 计算因子
    mom_df = calc_momentum(prices)
    tb_df = calc_trend_break(prices)
    rs_df = calc_relative_strength(prices)
    acc_df = calc_accel(prices)
    vp_df = calc_vp(prices, volumes)
    vol = prices.pct_change().rolling(20, min_periods=10).std() * np.sqrt(252)
    vol = vol.replace(0, np.nan)
    
    # 2. 组合得分
    combined = (mom_df * g.STRAT_W["mom"] + tb_df * g.STRAT_W["tb"] + 
                rs_df * g.STRAT_W["rs"] + acc_df * g.STRAT_W["acc"] + 
                vp_df * g.STRAT_W["vp"])
    combined = combined * (1.0 / (1.0 + vol * 0.15))
    
    ma60 = prices.rolling(60, min_periods=60).mean()
    ret20 = prices.pct_change(20)
    ret60 = prices.pct_change(60)
    
    # 3. Regime
    canary_brd, is_bull, is_choppy = compute_regime(prices, valid_symbols)
    g.canary_brd = canary_brd; g.is_bull = is_bull; g.is_choppy = is_choppy
    
    # 4. 筛选与分层
    layer_candidates = {"core": [], "commodity": [], "satellite": []}
    for sym in g.ATK_POOL:
        if sym not in valid_symbols: continue
        sc = sf(combined.iloc[-1].get(sym, np.nan))
        px = sf(prices.iloc[-1].get(sym, np.nan))
        ma_val = sf(ma60.iloc[-1].get(sym, np.nan))
        r20 = sf(ret20.iloc[-1].get(sym, np.nan))
        r60 = sf(ret60.iloc[-1].get(sym, np.nan))
        
        if np.isnan(sc) or np.isnan(px) or np.isnan(ma_val): continue
        if px < ma_val * g.MA_FLOOR: continue
        if r20 < g.RET20_FLOOR: continue
        if r60 < g.RET60_FLOOR: continue
        
        layer = g.LAYER.get(sym, "core")
        layer_candidates[layer].append((sym, sc))
        
    for layer in layer_candidates:
        layer_candidates[layer].sort(key=lambda x: x[1], reverse=True)
        
    div_cands_all = [x for x in layer_candidates["core"] if g.CAT.get(x[0]) in g.DIV_CATS]
    growth_all = [x for x in layer_candidates["core"] if g.CAT.get(x[0]) not in g.DIV_CATS]
    fb_cands_all = [x for x in growth_all if g.CAT.get(x[0]) in g.FB_CATS]
    
    core_cands = select_top(growth_all, g.CORE_TOP_N, g.CAT, g.BUCKET_LIM)
    div_cands = select_top(div_cands_all, g.DIV_TOP_N, g.CAT, g.BUCKET_LIM)
    fb_cands = select_top(fb_cands_all, g.FB_TOP_N, g.CAT, g.BUCKET_LIM)
    com_cands = select_top(layer_candidates["commodity"], g.COM_TOP_N, g.CAT, g.BUCKET_LIM)
    sat_cands = select_top(layer_candidates["satellite"], g.SAT_TOP_N, g.CAT, g.BUCKET_LIM)
    
    core_avg = float(np.mean([x[1] for x in core_cands])) if core_cands else -9.0
    div_avg = float(np.mean([x[1] for x in div_cands])) if div_cands else -9.0
    fb_avg = float(np.mean([x[1] for x in fb_cands])) if fb_cands else -9.0
    com_sc = com_cands[0][1] if com_cands else -9.0
    sat_sc = sat_cands[0][1] if sat_cands else -9.0
    
    core_growth_syms = [s for s in g.ATK_POOL if g.LAYER.get(s)=="core" and g.CAT.get(s) not in g.DIV_CATS]
    core_brd = len(growth_all) / max(len(core_growth_syms), 1)
    mkt_str = core_brd * 0.65 + canary_brd * 0.35
    
    eff_core_sc = max(core_avg, div_avg*0.92 if div_cands else -9.0, fb_avg*0.95 if fb_cands else -9.0)
    avg_sc = (eff_core_sc*0.48 + max(div_avg,0)*0.17 + max(fb_avg,0)*0.15 + max(com_sc,0)*0.12 + max(sat_sc,0)*0.08)
    
    atk_ratio = 0.0
    has_anchor = ((core_cands and core_avg >= g.CORE_MIN_SCORE) or
                  (div_cands and div_avg >= g.DIV_MIN_SCORE) or
                  (fb_cands and fb_avg >= g.FB_MIN_SCORE))
                  
    if has_anchor and mkt_str >= g.MIN_MKT_STRENGTH:
        if avg_sc >= g.FULL_TH and core_brd >= g.MIN_CORE_BREADTH: atk_ratio = g.FULL_RATIO
        elif avg_sc >= g.HALF_TH: atk_ratio = g.HALF_RATIO
        elif avg_sc >= -0.05: atk_ratio = g.LOW_RATIO
        
    if not is_bull: atk_ratio = min(atk_ratio, g.BEAR_CAP)
    if canary_brd < g.CANARY_RISK_MID: atk_ratio = min(atk_ratio, 0.40)
    elif canary_brd < g.CANARY_RISK_ON: atk_ratio = min(atk_ratio, 0.70)
    if is_choppy: atk_ratio = min(atk_ratio, g.CHOP_CAP)
    
    atk_budget = atk_ratio * (1.0 - g.CASH_RESERVE)
    proposed = {}
    
    # 5. 权重计算
    if (core_cands or div_cands or fb_cands or com_cands or sat_cands) and atk_budget > 0:
        targets = {"core": g.CORE_SHARE, "dividend": 0.0, "fallback": 0.0, "commodity": 0.0, "satellite": 0.0}
        
        if div_cands and div_avg >= g.DIV_MIN_SCORE and canary_brd >= g.DIV_CANARY_TH:
            targets["dividend"] = g.DIV_SHARE
            if not is_bull or canary_brd < g.CANARY_RISK_ON: targets["dividend"] = max(targets["dividend"], g.DIV_WEAK_SHARE)
            if is_choppy: targets["dividend"] = max(targets["dividend"], g.DIV_CHOP_SHARE)
            
        if fb_cands and fb_avg >= g.FB_MIN_SCORE:
            targets["fallback"] = g.FB_SHARE
            if not is_bull or canary_brd < g.CANARY_RISK_ON or mkt_str < 0.18:
                targets["fallback"] = max(targets["fallback"], g.FB_WEAK_SHARE)
            if is_choppy or (len(fb_cands_all)/max(len([s for s in core_growth_syms if g.CAT.get(s) in g.FB_CATS]),1) >= 0.2):
                targets["fallback"] = max(targets["fallback"], g.FB_CHOP_SHARE)
                
        if com_cands and com_sc >= g.COM_MIN_SCORE:
            targets["commodity"] = g.COM_SHARE
            if not is_bull: targets["commodity"] *= g.COM_BEAR_MULT
            elif canary_brd < g.CANARY_RISK_ON: targets["commodity"] *= g.COM_WEAK_MULT
            if is_choppy: targets["commodity"] *= g.CHOP_COM_MULT
            
        if sat_cands and sat_sc >= g.SAT_MIN_SCORE and is_bull and canary_brd >= g.SAT_CANARY_TH:
            targets["satellite"] = g.SAT_SHARE
        if is_choppy: targets["satellite"] = 0.0
        
        act_non_core = targets["dividend"] + targets["fallback"] + targets["commodity"] + targets["satellite"]
        targets["core"] = max(1.0 - act_non_core, 0.0)
        
        smap = {"core": core_cands, "dividend": div_cands, "fallback": fb_cands, "commodity": com_cands, "satellite": sat_cands}
        allocated = 0.0
        
        for lyr, tgt in targets.items():
            if tgt <= 0 or not smap[lyr]: continue
            bdg = atk_budget * tgt
            raw_w = {}
            for sym, sc in smap[lyr]:
                v = max(sf(vol.iloc[-1].get(sym, 0.25)), 0.08)
                tmp = g.ATTACK_TEMP + (0.1 if lyr == "satellite" else 0.0)
                raw_w[sym] = np.exp(sc * tmp) / v
            wts = clip_normalize(raw_w, bdg, g.ATTACK_MAX_SINGLE)
            allocated += sum(list(wts.values()))
            for sym, w in wts.items(): proposed[sym] = proposed.get(sym, 0.0) + w
            
        res_bdg = max(atk_budget - allocated, 0.0)
        if res_bdg > 1e-6 and core_cands:
            raw_c = {}
            for sym, sc in core_cands:
                v = max(sf(vol.iloc[-1].get(sym, 0.25)), 0.08)
                raw_c[sym] = np.exp(sc * g.ATTACK_TEMP) / v
            wts = clip_normalize(raw_c, res_bdg, g.ATTACK_MAX_SINGLE)
            for sym, w in wts.items(): proposed[sym] = proposed.get(sym, 0.0) + w
            
    # 防守分配
    def_bdg = max(1.0 - sum(list(proposed.values())) - g.CASH_RESERVE, 0.0)
    if def_bdg > 0.01:
        ret20 = prices.pct_change(20); ret60 = prices.pct_change(60); ret120 = prices.pct_change(120)
        def_mom = ret20 * 0.2 + ret60 * 0.35 + ret120 * 0.45
        dcands = []
        for sym in g.DEF_POOL:
            if sym not in valid_symbols: continue
            dm = sf(def_mom.iloc[-1].get(sym, -9.0))
            dcands.append((sym, dm))
        if dcands:
            dcands.sort(key=lambda x: x[1], reverse=True)
            sym = dcands[0][0]
            proposed[sym] = proposed.get(sym, 0.0) + def_bdg
            
    g.current_scores = {s: sf(combined.iloc[-1].get(s, np.nan)) for s in g.ATK_POOL if s in valid_symbols}
    return proposed

def rebalance(context):
    """每日定时调仓"""
    dt = context.current_dt
    
    if g.last_rebal_dt is not None:
        days_passed = (dt - g.last_rebal_dt).days
        if days_passed < g.MIN_HOLD_DAYS:
            return
            
    data = get_current_data()
    proposed = get_target_weights(context, data)
    
    if not proposed:
        return
        
    if not g.prev_weights:
        do_rebal = True
    else:
        to_mult = g.CHOP_TO_MULT if getattr(g, 'is_choppy', False) else 1.0
        sw_mult = g.CHOP_SW_MULT if getattr(g, 'is_choppy', False) else 1.0
        
        curr_def = sum([v for k,v in g.prev_weights.items() if k in g.DEF_POOL])
        prop_def = sum([v for k,v in proposed.items() if k in g.DEF_POOL])
        is_emg = prop_def >= (1 - g.EMG_ATK_RATIO) and curr_def <= (1 - g.EMG_PREV_ATK)
        
        if is_emg:
            do_rebal = True
        else:
            do_rebal, _ = should_rebalance(
                g.prev_weights, proposed, getattr(g, 'prev_scores', {}), getattr(g, 'current_scores', {}),
                g.TURNOVER_TH * to_mult, g.MIN_REBAL_TO,
                g.SWITCH_GAP * sw_mult, g.EXIT_GAP
            )
            
    if do_rebal:
        total_value = context.portfolio.total_value
        
        # 1. 计算所有目标价值
        target_values = {}
        for s, w in proposed.items():
            if w >= 1e-4:
                target_values[s] = total_value * w
                
        # 2. 卖出不再持有或需要减仓的标的 (先卖)
        for s in list(context.portfolio.positions.keys()):
            curr_val = context.portfolio.positions[s].value
            tgt_val = target_values.get(s, 0.0)
            if tgt_val < curr_val:
                order_target_value(s, tgt_val)
                
        # 3. 买入或加仓目标标的 (后买)
        for s, tgt_val in target_values.items():
            curr_val = context.portfolio.positions[s].value if s in context.portfolio.positions else 0.0
            if tgt_val > curr_val:
                order_target_value(s, tgt_val)
                
        g.prev_weights = proposed
        g.prev_scores = getattr(g, 'current_scores', {})
        g.last_rebal_dt = dt




