from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import mimetypes
import os
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse


SCRIPT_DIR = Path(__file__).resolve().parent
BASE_DIR = SCRIPT_DIR.parent
DASHBOARD_DIR = BASE_DIR / "dashboards" / "etf_rotation_dashboard"
CONFIG_DIR = BASE_DIR / "config"
AUTH_CONFIG = CONFIG_DIR / "web_auth.json"
FEISHU_WEBHOOK = CONFIG_DIR / "feishu_webhook.txt"
FEISHU_EVENT_TOKEN = CONFIG_DIR / "feishu_event_token.txt"
XUEQIU_CONFIG = CONFIG_DIR / "xueqiu_config.json"
XUEQIU_COOKIE = CONFIG_DIR / "xueqiu_cookie.txt"
DATA_JS = DASHBOARD_DIR / "data.js"
SESSION_COOKIE = "etf_dashboard_session"
SESSION_TTL_SECONDS = 12 * 60 * 60
PBKDF2_ITERATIONS = 210_000
RUN_TIMEOUT_SECONDS = 20 * 60

sessions: dict[str, dict[str, float | str]] = {}
run_lock = threading.Lock()


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def html_escape(value: object) -> str:
    return (
        str(value or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#39;")
    )


def hash_password(password: str, salt: str | None = None) -> dict[str, str | int]:
    raw_salt = base64.urlsafe_b64decode((salt + "===") if salt else b64(secrets.token_bytes(24)) + "===")
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        raw_salt,
        PBKDF2_ITERATIONS,
    )
    return {
        "algorithm": "pbkdf2_sha256",
        "iterations": PBKDF2_ITERATIONS,
        "salt": b64(raw_salt),
        "hash": b64(digest),
    }


def verify_password(password: str, account: dict) -> bool:
    salt = str(account.get("salt", ""))
    expected = str(account.get("hash", ""))
    iterations = int(account.get("iterations", PBKDF2_ITERATIONS))
    raw_salt = base64.urlsafe_b64decode(salt + "===")
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), raw_salt, iterations)
    return hmac.compare_digest(b64(digest), expected)


def load_auth_config() -> dict:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    if AUTH_CONFIG.exists():
        return json.loads(AUTH_CONFIG.read_text(encoding="utf-8"))

    default_account = hash_password("admin")
    config = {
        "username": "admin",
        **default_account,
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "password_changed_at": "",
    }
    AUTH_CONFIG.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
    return config


def save_auth_config(config: dict) -> None:
    AUTH_CONFIG.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")


def read_text(path: Path) -> str:
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8").strip()


def write_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value.strip(), encoding="utf-8")


def load_xueqiu_config() -> dict:
    if XUEQIU_CONFIG.exists():
        try:
            return json.loads(XUEQIU_CONFIG.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {
        "portfolio_code": "",
        "portfolio_market": "cn",
        "comment_template": "double_momentum_codex2 rebalance {signal_date} -> {exec_date}",
        "weight_threshold": 0.1,
        "rebalance_tolerance_pct": 2.0,
        "timeout": 20,
    }


def save_xueqiu_config(data: dict) -> None:
    current = load_xueqiu_config()
    current.update(data)
    XUEQIU_CONFIG.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")


def mask_secret(value: str, keep: int = 8) -> str:
    text = value.strip()
    if not text:
        return ""
    if len(text) <= keep * 2:
        return "*" * len(text)
    return f"{text[:keep]}...{text[-keep:]}"


def http_json(url: str, payload: dict, headers: dict | None = None, timeout: int = 15) -> tuple[int, str]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", **(headers or {})},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return int(resp.status), resp.read().decode("utf-8", errors="replace")


def http_get(url: str, headers: dict | None = None, timeout: int = 15) -> tuple[int, str]:
    req = urllib.request.Request(url, headers=headers or {}, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return int(resp.status), resp.read().decode("utf-8", errors="replace")


def dashboard_data_status() -> dict:
    if not DATA_JS.exists():
        return {"exists": False, "message": "data.js does not exist"}
    text = DATA_JS.read_text(encoding="utf-8", errors="replace")
    return {
        "exists": True,
        "size_kb": round(DATA_JS.stat().st_size / 1024, 1),
        "has_series": '"series":[' in text,
        "has_history": '"history":[' in text,
        "has_monthly": '"monthly":' in text,
        "generated_hint": text.split('"generatedAt":"', 1)[1].split('"', 1)[0] if '"generatedAt":"' in text else "",
        "range_start": text.split('"start":"', 1)[1].split('"', 1)[0] if '"start":"' in text else "",
        "range_end": text.split('"end":"', 1)[1].split('"', 1)[0] if '"end":"' in text else "",
    }


def load_dashboard_data() -> dict:
    if not DATA_JS.exists():
        raise FileNotFoundError("dashboard data.js does not exist")
    text = DATA_JS.read_text(encoding="utf-8", errors="replace").strip()
    if "=" not in text:
        raise ValueError("dashboard data.js format is invalid")
    json_text = text.split("=", 1)[1].strip()
    if json_text.endswith(";"):
        json_text = json_text[:-1].strip()
    return json.loads(json_text)


def fmt_weight(value: object) -> str:
    try:
        return f"{float(value):.0f}%"
    except (TypeError, ValueError):
        return "-"


def build_current_signal_text(source: str = "网页") -> str:
    data = load_dashboard_data()
    project = data.get("project", {})
    signal = data.get("signal", {})
    state = signal.get("state", {}) or {}
    xueqiu = data.get("xueqiu", {}) or {}
    health = data.get("dataHealth", {}) or {}
    holdings = data.get("targetHoldings", []) or []
    changes = xueqiu.get("changes") or signal.get("changes") or []

    lines = [
        "【ETF轮动 今日调仓】",
        f"触发来源：{source}",
        f"生成时间：{project.get('generatedAt') or '-'}",
        f"信号日：{signal.get('signalDate') or xueqiu.get('signalDate') or '-'}",
        f"执行日：{signal.get('execDate') or xueqiu.get('execDate') or '-'}",
        f"市场状态：{signal.get('marketStatus') or '-'}",
        f"综合得分：{state.get('avgScore', '-')}",
        "",
        "目标持仓：",
    ]

    if holdings:
        for item in holdings[:12]:
            lines.append(f"- {item.get('name', '-')} {item.get('symbol', '')}：{fmt_weight(item.get('weight'))}")
    else:
        lines.append("- 暂无目标持仓")

    lines.append("")
    lines.append("调仓变化：")
    if changes:
        for item in changes[:12]:
            current = fmt_weight(item.get("current"))
            target = fmt_weight(item.get("target"))
            delta = fmt_weight(item.get("delta"))
            lines.append(f"- {item.get('name', '-')} {item.get('symbol', '')}：{current} -> {target}，变化 {delta}")
    else:
        lines.append("- 最新信号没有需要提交的调仓变化")

    top_scores = signal.get("topScores") or []
    if top_scores:
        lines.append("")
        lines.append("强势候选：")
        for item in top_scores[:5]:
            symbol, name, score, category = (list(item) + ["", "", "", ""])[:4]
            lines.append(f"- {name} {symbol}：{score} 分，{category}")

    lines.extend(
        [
            "",
            f"数据质量：{health.get('freshCoveragePct', '-')}%，最新数据日 {health.get('referenceLatestDate') or '-'}",
            "提示：这是模型信号摘要，实盘操作前请自行复核。",
        ]
    )
    return "\n".join(lines)


def send_feishu_text(text: str) -> dict:
    webhook = read_text(FEISHU_WEBHOOK)
    if not webhook:
        return {"ok": False, "message": "飞书 Webhook 未配置"}
    status, body = http_json(
        webhook,
        {"msg_type": "text", "content": {"text": text}},
        timeout=20,
    )
    ok = 200 <= status < 300
    try:
        parsed = json.loads(body or "{}")
        if "StatusCode" in parsed:
            ok = ok and int(parsed.get("StatusCode", -1)) == 0
        if "code" in parsed:
            ok = ok and int(parsed.get("code", -1)) == 0
    except Exception:
        parsed = None
    return {
        "ok": ok,
        "http_status": status,
        "response": body[:1000],
        "parsed": parsed,
    }


def push_current_signal_to_feishu(source: str = "网页") -> dict:
    text = build_current_signal_text(source)
    result = send_feishu_text(text)
    result["message"] = "飞书推送成功" if result.get("ok") else "飞书推送失败"
    result["preview"] = text
    return result


def feishu_event_token_ok(payload: dict) -> bool:
    expected = read_text(FEISHU_EVENT_TOKEN)
    if not expected:
        return True
    header = payload.get("header") if isinstance(payload.get("header"), dict) else {}
    got = str(payload.get("token") or header.get("token") or "")
    return bool(got) and hmac.compare_digest(got, expected)


def extract_feishu_message_text(payload: dict) -> str:
    event = payload.get("event") if isinstance(payload.get("event"), dict) else {}
    message = event.get("message") if isinstance(event.get("message"), dict) else {}
    content = message.get("content") or event.get("text") or payload.get("text") or ""
    if isinstance(content, str):
        try:
            parsed = json.loads(content)
            if isinstance(parsed, dict):
                return str(parsed.get("text") or parsed.get("content") or "")
        except Exception:
            return content
    if isinstance(content, dict):
        return str(content.get("text") or content.get("content") or "")
    return ""


def handle_feishu_event(payload: dict) -> tuple[dict, HTTPStatus]:
    if payload.get("type") == "url_verification" or payload.get("challenge"):
        if not feishu_event_token_ok(payload):
            return {"ok": False, "message": "飞书事件 Token 校验失败"}, HTTPStatus.FORBIDDEN
        return {"challenge": payload.get("challenge", "")}, HTTPStatus.OK

    if not feishu_event_token_ok(payload):
        return {"ok": False, "message": "飞书事件 Token 校验失败"}, HTTPStatus.FORBIDDEN

    text = extract_feishu_message_text(payload)
    header = payload.get("header") if isinstance(payload.get("header"), dict) else {}
    event_type = str(header.get("event_type") or payload.get("type") or "")
    if event_type and event_type != "im.message.receive_v1":
        return {"ok": True, "message": f"事件已忽略：{event_type}"}, HTTPStatus.OK

    if any(keyword in text for keyword in ("今日调仓", "调仓", "ETF", "etf")):
        try:
            result = push_current_signal_to_feishu("飞书聊天命令")
        except Exception as exc:
            result = {"ok": False, "error": str(exc)}
        return {"ok": bool(result.get("ok")), "message": "已处理飞书聊天命令", "push": result}, HTTPStatus.OK

    return {"ok": True, "message": "未命中命令，已忽略", "text": text[:200]}, HTTPStatus.OK


def parse_json_body(raw_body: bytes) -> tuple[dict, str]:
    text = raw_body.decode("utf-8", errors="replace").strip()
    if not text:
        return {}, ""
    try:
        payload = json.loads(text)
        if isinstance(payload, dict):
            return payload, ""
        return {}, "JSON body must be an object"
    except json.JSONDecodeError as exc:
        return {}, f"JSON 格式不正确：{exc}"


def tail_text(text: str, max_chars: int = 8000) -> str:
    if len(text) <= max_chars:
        return text
    return text[-max_chars:]


def run_process(args: list[str], timeout: int = RUN_TIMEOUT_SECONDS) -> dict:
    started = time.time()
    try:
        result = subprocess.run(
            args,
            cwd=BASE_DIR,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        output = (result.stdout or "") + ("\n" + result.stderr if result.stderr else "")
        return {
            "ok": result.returncode == 0,
            "returncode": result.returncode,
            "elapsed_seconds": round(time.time() - started, 1),
            "command": " ".join(args),
            "output_tail": tail_text(output),
        }
    except subprocess.TimeoutExpired as exc:
        output = (exc.stdout or "") + ("\n" + exc.stderr if exc.stderr else "")
        return {
            "ok": False,
            "returncode": None,
            "elapsed_seconds": round(time.time() - started, 1),
            "command": " ".join(args),
            "error": f"Command timed out after {timeout} seconds",
            "output_tail": tail_text(output),
        }
    except Exception as exc:
        return {
            "ok": False,
            "returncode": None,
            "elapsed_seconds": round(time.time() - started, 1),
            "command": " ".join(args),
            "error": str(exc),
            "output_tail": "",
        }


def rebuild_dashboard_step() -> dict:
    return run_process([sys.executable, str(DASHBOARD_DIR / "build_dashboard.py")], timeout=180)


def run_update_pipeline(mode: str) -> dict:
    if not run_lock.acquire(blocking=False):
        return {"ok": False, "message": "已有更新任务正在运行，请稍后再试。"}

    started = time.time()
    try:
        steps: list[dict] = []
        if mode == "xueqiu":
            steps.append(
                run_process(
                    [
                        sys.executable,
                        str(BASE_DIR / "src" / "step4_daily_signal.py"),
                        "--skip-refresh",
                        "--dry-run",
                        "--xq-dry-run",
                    ],
                    timeout=RUN_TIMEOUT_SECONDS,
                )
            )
        else:
            steps.append(
                run_process(
                    [
                        sys.executable,
                        str(BASE_DIR / "src" / "run_all.py"),
                        "--no-dashboard",
                        "--dry-run",
                    ],
                    timeout=RUN_TIMEOUT_SECONDS,
                )
            )

        if steps[-1].get("ok"):
            steps.append(rebuild_dashboard_step())

        ok = all(step.get("ok") for step in steps)
        return {
            "ok": ok,
            "mode": mode,
            "message": "更新完成" if ok else "更新失败，请查看日志尾部",
            "elapsed_seconds": round(time.time() - started, 1),
            "steps": steps,
            "data": dashboard_data_status(),
        }
    finally:
        run_lock.release()


def make_session(username: str) -> str:
    token = secrets.token_urlsafe(36)
    sessions[token] = {"username": username, "expires_at": time.time() + SESSION_TTL_SECONDS}
    return token


def clean_sessions() -> None:
    now = time.time()
    expired = [token for token, item in sessions.items() if float(item.get("expires_at", 0)) <= now]
    for token in expired:
        sessions.pop(token, None)


def html_page(title: str, body: str) -> bytes:
    return f"""<!doctype html>
<html lang="zh-CN">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>{title}</title>
    <style>
      :root {{
        --bg: #f6f2e8;
        --ink: #17221d;
        --muted: #68746c;
        --line: rgba(23, 34, 29, .14);
        --green: #136f52;
        --red: #b74235;
      }}
      * {{ box-sizing: border-box; }}
      body {{
        margin: 0;
        min-height: 100vh;
        display: grid;
        place-items: center;
        padding: 24px;
        color: var(--ink);
        font-family: "Microsoft YaHei UI", Arial, sans-serif;
        background: linear-gradient(135deg, #f6f2e8, #fffaf0 52%, #e6dcc9);
      }}
      main {{
        width: min(920px, 100%);
        padding: 28px;
        border: 1px solid var(--line);
        border-radius: 10px;
        background: rgba(255, 252, 244, .92);
        box-shadow: 0 22px 70px rgba(52, 43, 28, .13);
      }}
      h1 {{ margin: 0 0 8px; font-size: 24px; }}
      p {{ margin: 0 0 22px; color: var(--muted); line-height: 1.7; }}
      label {{ display: grid; gap: 7px; margin: 14px 0; font-weight: 700; }}
      input, textarea {{
        width: 100%;
        padding: 12px 13px;
        border: 1px solid var(--line);
        border-radius: 8px;
        font: inherit;
        background: #fff;
      }}
      textarea {{ min-height: 110px; resize: vertical; }}
      .two {{ display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }}
      .panel {{ padding: 16px; border: 1px solid var(--line); border-radius: 8px; margin: 16px 0; background: rgba(255,255,255,.48); }}
      .row {{ display: flex; gap: 10px; flex-wrap: wrap; }}
      .row button, .row a.button {{ width: auto; padding: 0 18px; }}
      code {{ padding: 2px 6px; border-radius: 5px; background: rgba(23,34,29,.08); }}
      pre {{ white-space: pre-wrap; word-break: break-word; padding: 12px; border-radius: 8px; background: rgba(23,34,29,.06); }}
      @media (max-width: 720px) {{ .two {{ grid-template-columns: 1fr; }} }}
      button, a.button {{
        display: inline-flex;
        align-items: center;
        justify-content: center;
        width: 100%;
        min-height: 42px;
        margin-top: 12px;
        border: 0;
        border-radius: 8px;
        color: #fff;
        background: var(--green);
        font: inherit;
        font-weight: 800;
        text-decoration: none;
        cursor: pointer;
      }}
      a.text {{ display: block; margin-top: 16px; color: var(--green); text-align: center; font-weight: 700; }}
      .error {{ padding: 10px 12px; border-radius: 8px; color: var(--red); background: rgba(183, 66, 53, .08); }}
      .ok {{ padding: 10px 12px; border-radius: 8px; color: var(--green); background: rgba(19, 111, 82, .08); }}
    </style>
  </head>
  <body>{body}</body>
</html>""".encode("utf-8")


class DashboardHandler(BaseHTTPRequestHandler):
    server_version = "ETFDashboard/1.0"

    def log_message(self, fmt: str, *args) -> None:
        print(f"{self.address_string()} - {fmt % args}")

    @property
    def auth_config(self) -> dict:
        return self.server.auth_config  # type: ignore[attr-defined]

    def read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length", "0") or 0)
        return self.rfile.read(length) if length else b""

    def cookies(self) -> SimpleCookie:
        cookie = SimpleCookie()
        cookie.load(self.headers.get("Cookie", ""))
        return cookie

    def current_user(self) -> str | None:
        clean_sessions()
        morsel = self.cookies().get(SESSION_COOKIE)
        if not morsel:
            return None
        item = sessions.get(morsel.value)
        if not item or float(item.get("expires_at", 0)) <= time.time():
            return None
        item["expires_at"] = time.time() + SESSION_TTL_SECONDS
        return str(item.get("username"))

    def send_bytes(
        self,
        body: bytes,
        status: HTTPStatus = HTTPStatus.OK,
        content_type: str = "text/html; charset=utf-8",
        headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, payload: dict, status: HTTPStatus = HTTPStatus.OK) -> None:
        self.send_bytes(
            json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            status=status,
            content_type="application/json; charset=utf-8",
        )

    def redirect(self, location: str, headers: dict[str, str] | None = None) -> None:
        self.send_response(HTTPStatus.SEE_OTHER)
        self.send_header("Location", location)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()

    def require_login(self) -> bool:
        if self.current_user():
            return True
        self.redirect("/login")
        return False

    def login_page(self, error: str = "") -> bytes:
        error_html = f'<div class="error">{error}</div>' if error else ""
        return html_page(
            "登录 - ETF基金轮动看板",
            f"""<main>
  <h1>ETF基金轮动看板</h1>
  <p>请输入账号密码访问看板。默认账号和密码均为 admin，首次登录后建议立刻修改密码。</p>
  {error_html}
  <form method="post" action="/login">
    <label>账号<input name="username" autocomplete="username" required /></label>
    <label>密码<input name="password" type="password" autocomplete="current-password" required /></label>
    <button type="submit">登录</button>
  </form>
</main>""",
        )

    def change_password_page(self, message: str = "", ok: bool = False) -> bytes:
        notice = ""
        if message:
            notice = f'<div class="{"ok" if ok else "error"}">{message}</div>'
        return html_page(
            "修改密码 - ETF基金轮动看板",
            f"""<main>
  <h1>修改密码</h1>
  <p>这里只允许当前账号修改密码，不提供注册入口。</p>
  {notice}
  <form method="post" action="/change-password">
    <label>当前密码<input name="old_password" type="password" autocomplete="current-password" required /></label>
    <label>新密码<input name="new_password" type="password" autocomplete="new-password" minlength="6" required /></label>
    <label>确认新密码<input name="confirm_password" type="password" autocomplete="new-password" minlength="6" required /></label>
    <button type="submit">保存新密码</button>
  </form>
  <a class="text" href="/">返回看板</a>
</main>""",
        )

    def admin_page(self) -> bytes:
        xq = load_xueqiu_config()
        webhook = read_text(FEISHU_WEBHOOK)
        event_token = read_text(FEISHU_EVENT_TOKEN)
        cookie = read_text(XUEQIU_COOKIE)
        data_status = dashboard_data_status()
        return html_page(
            "接口配置 - ETF基金轮动看板",
            f"""<main>
  <h1>接口配置中心</h1>
  <p>这里保存飞书和雪球接口配置，只允许登录用户访问。Cookie 和 Webhook 只保存在服务器本地 <code>config/</code> 目录。</p>

  <section class="panel">
    <h2>看板历史数据</h2>
    <p>当前数据文件：{data_status.get('size_kb', 0)} KB，生成时间：{data_status.get('generated_hint') or '-'}，区间：{data_status.get('range_start') or '-'} 至 {data_status.get('range_end') or '-'}</p>
    <pre id="dataStatus">{json.dumps(data_status, ensure_ascii=False, indent=2)}</pre>
  </section>

  <section class="panel">
    <h2>飞书推送</h2>
    <label>Webhook URL
      <input id="feishuWebhook" value="{html_escape(webhook)}" placeholder="https://open.feishu.cn/open-apis/bot/v2/hook/..." />
    </label>
    <label>事件回调 Verification Token
      <input id="feishuEventToken" value="{html_escape(event_token)}" placeholder="飞书开放平台事件订阅里的 Verification Token" />
    </label>
    <p>聊天框输入“今日调仓 @机器人”需要飞书开放平台事件订阅。回调地址填 <code>http://yangugu.xyz:8088/api/feishu/events</code>；如果以后配好 HTTPS，就填 <code>https://yangugu.xyz/api/feishu/events</code>。事件加密先不要开启。</p>
    <p>当前保存：{mask_secret(webhook) or '未配置'}</p>
    <div class="row">
      <button type="button" onclick="saveFeishu(false)">保存</button>
      <button type="button" onclick="saveFeishu(true)">保存并测试</button>
    </div>
  </section>

  <section class="panel">
    <h2>雪球组合</h2>
    <div class="two">
      <label>组合代码
        <input id="portfolioCode" value="{html_escape(str(xq.get('portfolio_code', '')))}" placeholder="例如 ZH3603775" />
      </label>
      <label>调仓容忍度 %
        <input id="rebalanceTolerance" value="{html_escape(str(xq.get('rebalance_tolerance_pct', 2.0)))}" />
      </label>
    </div>
    <label>雪球网页 Cookie
      <textarea id="xueqiuCookie" placeholder="粘贴 xueqiu.com 网页端完整 Cookie">{html_escape(cookie)}</textarea>
    </label>
    <p>当前 Cookie：{mask_secret(cookie) or '未配置'}</p>
    <div class="row">
      <button type="button" onclick="saveXueqiu(false)">保存</button>
      <button type="button" onclick="saveXueqiu(true)">保存并测试登录态</button>
    </div>
  </section>

  <section class="panel">
    <h2>操作结果</h2>
    <pre id="result">等待操作...</pre>
  </section>

  <div class="row">
    <a class="button" href="/">返回看板</a>
    <a class="button" href="/change-password">修改登录密码</a>
    <a class="button" href="/logout">退出登录</a>
  </div>
</main>
<script>
async function postJson(url, data) {{
  const resp = await fetch(url, {{
    method: "POST",
    headers: {{"Content-Type": "application/json"}},
    body: JSON.stringify(data)
  }});
  const json = await resp.json();
  document.querySelector("#result").textContent = JSON.stringify(json, null, 2);
}}
function saveFeishu(test) {{
  postJson("/api/admin/feishu", {{
    webhook: document.querySelector("#feishuWebhook").value,
    event_token: document.querySelector("#feishuEventToken").value,
    test
  }});
}}
function saveXueqiu(test) {{
  postJson("/api/admin/xueqiu", {{
    portfolio_code: document.querySelector("#portfolioCode").value,
    rebalance_tolerance_pct: document.querySelector("#rebalanceTolerance").value,
    cookie: document.querySelector("#xueqiuCookie").value,
    test
  }});
}}
</script>""",
        )

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        if path == "/api/feishu/events":
            query = parse_qs(parsed.query)
            challenge = query.get("challenge", [""])[0]
            if challenge:
                self.send_json({"challenge": challenge})
            else:
                self.send_json({"ok": True, "message": "Feishu callback endpoint is ready"})
            return
        if path == "/login":
            if self.current_user():
                self.redirect("/")
                return
            self.send_bytes(self.login_page())
            return
        if path == "/logout":
            morsel = self.cookies().get(SESSION_COOKIE)
            if morsel:
                sessions.pop(morsel.value, None)
            self.redirect("/login", {"Set-Cookie": f"{SESSION_COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"})
            return
        if path == "/change-password":
            if not self.require_login():
                return
            self.send_bytes(self.change_password_page())
            return
        if path == "/admin":
            if not self.require_login():
                return
            self.send_bytes(self.admin_page())
            return
        if path == "/api/admin/status":
            if not self.require_login():
                return
            self.send_json(
                {
                    "ok": True,
                    "data": dashboard_data_status(),
                    "feishu": {
                        "configured": bool(read_text(FEISHU_WEBHOOK)),
                        "event_token_configured": bool(read_text(FEISHU_EVENT_TOKEN)),
                    },
                    "xueqiu": {
                        "configured": bool(read_text(XUEQIU_COOKIE)),
                        "portfolio_code": load_xueqiu_config().get("portfolio_code", ""),
                    },
                }
            )
            return
        if path == "/healthz":
            self.send_bytes(b"ok", content_type="text/plain; charset=utf-8")
            return
        if not self.require_login():
            return
        self.serve_dashboard_file(path)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        raw_body = self.read_body()
        is_json = "application/json" in (self.headers.get("Content-Type", "") or "")
        if path == "/api/feishu/events":
            payload, error = parse_json_body(raw_body)
            if error:
                self.send_json({"ok": False, "message": error}, HTTPStatus.BAD_REQUEST)
                return
            result, status = handle_feishu_event(payload)
            self.send_json(result, status)
            return

        form = {} if is_json else parse_qs(raw_body.decode("utf-8", errors="replace"))
        payload, error = parse_json_body(raw_body) if is_json else ({}, "")
        if error:
            self.send_json({"ok": False, "message": error}, HTTPStatus.BAD_REQUEST)
            return
        if path == "/login":
            username = form.get("username", [""])[0].strip()
            password = form.get("password", [""])[0]
            if username == self.auth_config.get("username") and verify_password(password, self.auth_config):
                token = make_session(username)
                cookie = f"{SESSION_COOKIE}={token}; Path=/; Max-Age={SESSION_TTL_SECONDS}; HttpOnly; SameSite=Lax"
                self.redirect("/", {"Set-Cookie": cookie})
                return
            self.send_bytes(self.login_page("账号或密码不正确"), status=HTTPStatus.UNAUTHORIZED)
            return

        if path == "/api/admin/feishu":
            if not self.require_login():
                return
            webhook = str(payload.get("webhook", "")).strip()
            event_token = str(payload.get("event_token", "")).strip()
            should_test = bool(payload.get("test", False))
            if webhook and not webhook.startswith("https://open.feishu.cn/open-apis/bot/v2/hook/"):
                self.send_json({"ok": False, "message": "飞书 Webhook 格式不正确"}, HTTPStatus.BAD_REQUEST)
                return
            write_text(FEISHU_WEBHOOK, webhook)
            write_text(FEISHU_EVENT_TOKEN, event_token)
            result = {
                "ok": True,
                "message": "飞书配置已保存",
                "configured": bool(webhook),
                "event_token_configured": bool(event_token),
                "event_callback": "/api/feishu/events",
            }
            if should_test and webhook:
                try:
                    status, body = http_json(
                        webhook,
                        {
                            "msg_type": "text",
                            "content": {"text": "ETF轮动看板：飞书 Webhook 测试成功"},
                        },
                    )
                    result.update({"test_ok": 200 <= status < 300, "http_status": status, "response": body[:500]})
                except Exception as exc:
                    result.update({"test_ok": False, "error": str(exc)})
            self.send_json(result)
            return

        if path == "/api/admin/xueqiu":
            if not self.require_login():
                return
            portfolio_code = str(payload.get("portfolio_code", "")).strip()
            cookie = str(payload.get("cookie", "")).strip()
            tolerance_raw = str(payload.get("rebalance_tolerance_pct", "2.0")).strip()
            should_test = bool(payload.get("test", False))
            try:
                tolerance = float(tolerance_raw)
            except ValueError:
                tolerance = 2.0
            save_xueqiu_config(
                {
                    "portfolio_code": portfolio_code,
                    "portfolio_market": "cn",
                    "rebalance_tolerance_pct": tolerance,
                }
            )
            write_text(XUEQIU_COOKIE, cookie)
            result = {
                "ok": True,
                "message": "雪球配置已保存",
                "portfolio_code": portfolio_code,
                "cookie_configured": bool(cookie),
            }
            if should_test:
                if not portfolio_code or not cookie:
                    result.update({"test_ok": False, "error": "请先填写组合代码和 Cookie"})
                else:
                    try:
                        headers = {
                            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/122 Safari/537.36",
                            "Cookie": cookie,
                            "Referer": f"https://xueqiu.com/p/update?action=holdings&symbol={portfolio_code}",
                            "Accept": "application/json,text/plain,*/*",
                        }
                        status, body = http_get(
                            f"https://xueqiu.com/cubes/rebalancing/current.json?cube_symbol={portfolio_code}",
                            headers=headers,
                        )
                        lower = body.lower()
                        logged_in = status == 200 and "holdings" in lower and "login" not in lower
                        result.update(
                            {
                                "test_ok": logged_in,
                                "http_status": status,
                                "message": "雪球登录态测试通过" if logged_in else "雪球返回异常，Cookie 可能失效",
                                "response_preview": body[:800],
                            }
                        )
                    except urllib.error.HTTPError as exc:
                        result.update({"test_ok": False, "http_status": exc.code, "error": exc.read().decode("utf-8", errors="replace")[:800]})
                    except Exception as exc:
                        result.update({"test_ok": False, "error": str(exc)})
            self.send_json(result)
            return

        if path == "/api/admin/push-feishu":
            if not self.require_login():
                return
            source = str(payload.get("source", "网页按钮")).strip() or "网页按钮"
            try:
                self.send_json(push_current_signal_to_feishu(source))
            except Exception as exc:
                self.send_json({"ok": False, "message": "飞书推送失败", "error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
            return

        if path == "/api/admin/run-update":
            if not self.require_login():
                return
            mode = str(payload.get("mode", "full")).strip().lower()
            if mode not in {"full", "xueqiu"}:
                self.send_json({"ok": False, "message": "Unknown update mode"}, HTTPStatus.BAD_REQUEST)
                return
            self.send_json(run_update_pipeline(mode))
            return

        if path == "/change-password":
            if not self.require_login():
                return
            old_password = form.get("old_password", [""])[0]
            new_password = form.get("new_password", [""])[0]
            confirm_password = form.get("confirm_password", [""])[0]
            if not verify_password(old_password, self.auth_config):
                self.send_bytes(self.change_password_page("当前密码不正确"), status=HTTPStatus.BAD_REQUEST)
                return
            if len(new_password) < 6:
                self.send_bytes(self.change_password_page("新密码至少 6 位"), status=HTTPStatus.BAD_REQUEST)
                return
            if new_password != confirm_password:
                self.send_bytes(self.change_password_page("两次输入的新密码不一致"), status=HTTPStatus.BAD_REQUEST)
                return
            self.auth_config.update(hash_password(new_password))
            self.auth_config["password_changed_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            save_auth_config(self.auth_config)
            sessions.clear()
            self.send_bytes(self.login_page("密码已修改，请用新密码重新登录"))
            return

        self.send_error(HTTPStatus.NOT_FOUND)

    def serve_dashboard_file(self, request_path: str) -> None:
        if request_path in ("", "/"):
            file_path = DASHBOARD_DIR / "index.html"
        else:
            relative = unquote(request_path.lstrip("/"))
            if relative.startswith(("src/", "config/", "results/", ".venv/")):
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            file_path = DASHBOARD_DIR / relative

        try:
            resolved = file_path.resolve()
            resolved.relative_to(DASHBOARD_DIR.resolve())
        except ValueError:
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        if not resolved.exists() or not resolved.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        body = resolved.read_bytes()
        content_type = mimetypes.guess_type(str(resolved))[0] or "application/octet-stream"
        if resolved.suffix in {".html", ".css", ".js"}:
            content_type += "; charset=utf-8"
        self.send_bytes(body, content_type=content_type)


def run(host: str, port: int) -> None:
    auth_config = load_auth_config()
    server = ThreadingHTTPServer((host, port), DashboardHandler)
    server.auth_config = auth_config  # type: ignore[attr-defined]
    print("=" * 60)
    print("  ETF dashboard web server")
    print("=" * 60)
    print(f"  Local:   http://127.0.0.1:{port}")
    print(f"  Network: http://{host}:{port}" if host != "0.0.0.0" else f"  Network: http://<本机IP>:{port}")
    print(f"  User:    {auth_config.get('username')}")
    print("  Default password is admin until you change it.")
    print("  Stop: Ctrl+C")
    print("=" * 60)
    server.serve_forever()


def main() -> int:
    parser = argparse.ArgumentParser(description="Password-protected ETF dashboard server")
    parser.add_argument("--host", default=os.environ.get("ETF_WEB_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", os.environ.get("ETF_WEB_PORT", "8000"))))
    args = parser.parse_args()
    run(args.host, args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
