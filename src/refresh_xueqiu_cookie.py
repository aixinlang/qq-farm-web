"""
Browser-assisted Xueqiu cookie refresh.

This script launches a real Chromium session. You log in normally, then the
current Xueqiu cookies are exported to config/xueqiu_cookie.txt for reuse.
"""

from __future__ import annotations

import json
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
BASE_DIR = SCRIPT_DIR.parent if SCRIPT_DIR.name == "src" else SCRIPT_DIR
SRC_DIR = SCRIPT_DIR if SCRIPT_DIR.name == "src" else BASE_DIR
CONFIG_DIR = BASE_DIR / "config"
COOKIE_PATH = CONFIG_DIR / "xueqiu_cookie.txt"
CONFIG_PATH = CONFIG_DIR / "xueqiu_config.json"
BROWSER_DIR = CONFIG_DIR / ".xueqiu_browser"


def load_portfolio_code() -> str:
    if not CONFIG_PATH.exists():
        return ""
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        return str(data.get("portfolio_code", "")).strip()
    except Exception:
        return ""


def try_open_xueqiu(page, urls: list[str]) -> tuple[bool, str]:
    last_error = ""
    for url in urls:
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=120000)
            return True, url
        except Exception as exc:
            last_error = str(exc)
            print(f"  Navigation failed: {url}")
            print(f"  Reason: {exc}")
    return False, last_error


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        print(f"Playwright is unavailable: {exc}")
        print("Please install Playwright first, then retry.")
        return 1

    portfolio_code = load_portfolio_code()
    target_url = (
        f"https://xueqiu.com/p/update?action=holdings&symbol={portfolio_code}"
        if portfolio_code
        else "https://xueqiu.com/"
    )
    BROWSER_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)

    print("=" * 60)
    print("  Refresh Xueqiu Cookie")
    print("=" * 60)
    print("  A Chromium window will open with a persistent local profile.")
    print("  Please log in to Xueqiu normally in that window.")
    print("  After the page is fully logged in, return here and press Enter.")
    print(f"  Target URL: {target_url}")

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(BROWSER_DIR),
            headless=False,
        )
        page = context.new_page()
        opened, opened_target = try_open_xueqiu(
            page,
            [
                target_url,
                "https://xueqiu.com/",
            ],
        )
        if opened:
            print(f"  Browser opened: {opened_target}")
        else:
            print("  Automatic navigation failed, but the browser window is open.")
            print("  Please manually open Xueqiu in that window, log in, then come back here.")
            print(f"  Last navigation error: {opened_target}")
        input("  Press Enter after you confirm the browser is logged in...")

        cookies = context.cookies()
        xq_cookies = []
        for item in cookies:
            domain = str(item.get("domain", ""))
            if "xueqiu.com" not in domain:
                continue
            name = str(item.get("name", "")).strip()
            value = str(item.get("value", "")).strip()
            if not name:
                continue
            xq_cookies.append((name, value))

        if not xq_cookies:
            print("  No Xueqiu cookies were captured. Please confirm login succeeded.")
            context.close()
            return 1

        cookie_text = "; ".join(f"{name}={value}" for name, value in xq_cookies)
        COOKIE_PATH.write_text(cookie_text, encoding="utf-8")
        context.close()

    print(f"  Cookie saved to: {COOKIE_PATH}")

    try:
        import sys
        sys.path.insert(0, str(SRC_DIR))
        import xueqiu_adapter as xq

        config = xq.load_config(CONFIG_DIR)
        session = xq.create_session(config)
        auth = xq.check_login_state(session, config)
        status = "passed" if auth.get("ok") else "failed"
        print(f"  Login check {status}: {auth.get('detail')}")
    except Exception as exc:
        print(f"  Cookie saved, but follow-up login check failed: {exc}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
