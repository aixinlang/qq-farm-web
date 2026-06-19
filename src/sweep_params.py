import json
import sys
import traceback
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
BASE_DIR = SCRIPT_DIR.parent if SCRIPT_DIR.name == "src" else SCRIPT_DIR
sys.path.insert(0, str(SCRIPT_DIR))

from step2_backtest import (
    P,
    QFQ_DIR,
    compute_metrics,
    generate_signals,
    load_amount_matrix,
    load_price_matrix,
    load_volume_matrix,
    run_backtest,
)


def run_sweep():
    print("Loading data...")
    price_qfq = load_price_matrix(QFQ_DIR, "close")
    volume = load_volume_matrix(QFQ_DIR)
    amount = load_amount_matrix(QFQ_DIR)

    bench_close = (
        price_qfq[P.MARKET_FILTER_SYMBOL]
        if P.MARKET_FILTER_SYMBOL in price_qfq.columns
        else price_qfq.iloc[:, 0]
    )

    freq_options = [
        {"name": "Daily", "days": (0, 1, 2, 3, 4), "min_hold": 1},
        {"name": "Weekly", "days": (4,), "min_hold": 4},
        {"name": "Bi-Weekly", "days": (4,), "min_hold": 9},
    ]

    conc_options = [
        {"name": "Low", "core": 4, "div": 2, "max_single": 0.34},
        {"name": "Mid", "core": 3, "div": 1, "max_single": 0.45},
        {"name": "High", "core": 2, "div": 1, "max_single": 0.60},
    ]

    results = []

    for freq in freq_options:
        for conc in conc_options:
            print(f"Running: {freq['name']} + {conc['name']}")
            P.REBALANCE_DAYS_CFG = freq["days"]
            P.REBALANCE_MIN_HOLD_DAYS = freq["min_hold"]
            P.CORE_TOP_N = conc["core"]
            P.DIVIDEND_TOP_N = conc["div"]
            P.ATTACK_MAX_SINGLE = conc["max_single"]

            try:
                target_weights, meta_df = generate_signals(price_qfq, volume, amount)
                portfolio_df, trades_df, _ = run_backtest(target_weights, price_qfq, meta_df)
                metrics = compute_metrics(portfolio_df, trades_df, bench_close)

                result = {
                    "Freq": freq["name"],
                    "Conc": conc["name"],
                    "Ann_Ret": metrics.get("annual_return", 0),
                    "Max_DD": metrics.get("max_drawdown", 0),
                    "Sharpe": metrics.get("sharpe_ratio", 0),
                    "Win_Rate": metrics.get("win_rate", 0),
                    "Trades": metrics.get("total_trades", 0),
                    "Reb_Days": metrics.get("rebalance_days", 0),
                }
                print(result)
                results.append(result)
            except Exception as exc:
                print(f"Error in {freq['name']} + {conc['name']}: {exc}")
                traceback.print_exc()

    output_path = BASE_DIR / "results" / "sweep_results.json"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print(f"Sweep complete: {output_path}")


if __name__ == "__main__":
    run_sweep()
