from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import mimetypes
import os
import secrets
import time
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
SESSION_COOKIE = "etf_dashboard_session"
SESSION_TTL_SECONDS = 12 * 60 * 60
PBKDF2_ITERATIONS = 210_000

sessions: dict[str, dict[str, float | str]] = {}


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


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
        width: min(420px, 100%);
        padding: 28px;
        border: 1px solid var(--line);
        border-radius: 10px;
        background: rgba(255, 252, 244, .92);
        box-shadow: 0 22px 70px rgba(52, 43, 28, .13);
      }}
      h1 {{ margin: 0 0 8px; font-size: 24px; }}
      p {{ margin: 0 0 22px; color: var(--muted); line-height: 1.7; }}
      label {{ display: grid; gap: 7px; margin: 14px 0; font-weight: 700; }}
      input {{
        width: 100%;
        padding: 12px 13px;
        border: 1px solid var(--line);
        border-radius: 8px;
        font: inherit;
        background: #fff;
      }}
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

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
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
        if path == "/healthz":
            self.send_bytes(b"ok", content_type="text/plain; charset=utf-8")
            return
        if not self.require_login():
            return
        self.serve_dashboard_file(path)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        form = parse_qs(self.read_body().decode("utf-8", errors="replace"))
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
