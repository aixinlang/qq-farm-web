"""
One-click pipeline runner.

Default order:
  Step 1 data download -> Step 2 backtest -> Step 4 daily signal -> Step 3 dashboard

Usage:
  python run_all.py
  python run_all.py --skip-dl
  python run_all.py --skip-bt
  python run_all.py --skip-signal
  python run_all.py --wfv
  python run_all.py --dry-run
  python run_all.py --xq-dry-run
  python run_all.py --xq-sync
  python run_all.py --intraday --skip-dl --skip-bt --xq-sync
  python run_all.py --no-dashboard
  python run_all.py --setup-webhook
  python run_all.py --setup-xq
"""

import os
import signal
import socket
import subprocess
import sys
import hashlib
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
BASE_DIR = SCRIPT_DIR.parent if SCRIPT_DIR.name == "src" else SCRIPT_DIR
SRC_DIR = BASE_DIR / "src" if (BASE_DIR / "src").exists() else BASE_DIR
PYTHON_EXE = sys.executable
DASHBOARD_PORT = 8501


def build_workspace_fingerprint(path: Path) -> str:
    return hashlib.sha1(str(path.resolve()).encode("utf-8")).hexdigest()[:12]


def get_listener_pid(port: int) -> int | None:
    if os.name == "nt":
        result = subprocess.run(
            ["netstat", "-ano", "-p", "tcp"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
        )
        for line in result.stdout.splitlines():
            parts = line.split()
            if len(parts) < 5 or parts[0].upper() != "TCP":
                continue
            local_addr = parts[1]
            state = parts[3].upper()
            pid = parts[4]
            if state != "LISTENING":
                continue
            if local_addr.rsplit(":", 1)[-1] == str(port):
                try:
                    return int(pid)
                except ValueError:
                    return None
        return None

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        if sock.connect_ex(("127.0.0.1", port)) != 0:
            return None

    result = subprocess.run(
        ["lsof", "-ti", f"tcp:{port}"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
    )
    for line in result.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            return int(line)
        except ValueError:
            continue
    return None


def get_process_command_line(pid: int) -> str:
    if os.name == "nt":
        ps_cmd = (
            f'$p = Get-CimInstance Win32_Process -Filter "ProcessId = {pid}"; '
            'if ($p) { $p.CommandLine }'
        )
        result = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
        )
        return result.stdout.strip()

    result = subprocess.run(
        ["ps", "-p", str(pid), "-o", "command="],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
    )
    return result.stdout.strip()


def is_current_dashboard_process(
    pid: int,
    dashboard_py: str,
    workspace_dir: Path,
    workspace_fingerprint: str,
) -> bool:
    command_line = get_process_command_line(pid)
    if not command_line:
        return False

    dashboard_norm = os.path.normcase(os.path.normpath(str(Path(dashboard_py).resolve())))
    command_norm = os.path.normcase(command_line.replace("/", "\\"))
    workspace_norm = os.path.normcase(os.path.normpath(str(workspace_dir.resolve())))
    fingerprint_flag = f"--workspace-fingerprint={workspace_fingerprint}".lower()
    workspace_flag = f"--workspace-dir={workspace_norm}".lower()
    return (
        dashboard_norm in command_norm
        and workspace_norm in command_norm
        and fingerprint_flag in command_norm
        and workspace_flag in command_norm
    )


def terminate_process(pid: int) -> bool:
    if pid <= 0:
        return False

    if os.name == "nt":
        result = subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
        )
        return result.returncode == 0

    try:
        os.kill(pid, signal.SIGTERM)
        return True
    except OSError:
        return False


def run_step(script_name: str, extra_args: list[str] | None = None) -> None:
    cmd = [PYTHON_EXE, str(SRC_DIR / script_name)]
    if extra_args:
        cmd.extend(extra_args)

    print(f"\n{'=' * 60}")
    print(f"  Run: {script_name}")
    print(f"  Python: {PYTHON_EXE}")
    print(f"{'=' * 60}")

    os.chdir(BASE_DIR)
    result = subprocess.run(cmd)
    if result.returncode != 0:
        print(f"\n[ERROR] {script_name} failed, exit code: {result.returncode}")
        sys.exit(result.returncode)

    print(f"\n[OK] {script_name} completed")


def launch_dashboard() -> None:
    dashboard_py = str((SRC_DIR / "step3_dashboard.py").resolve())
    workspace_dir = BASE_DIR.resolve()
    workspace_fingerprint = build_workspace_fingerprint(workspace_dir)

    print("\n" + "=" * 60)
    print("  Launch Streamlit dashboard")
    print("=" * 60)
    print(f"  URL: http://localhost:{DASHBOARD_PORT}")
    print(f"  Workspace: {workspace_dir}")
    print(f"  Workspace fingerprint: {workspace_fingerprint}")

    listener_pid = get_listener_pid(DASHBOARD_PORT)
    if listener_pid:
        if is_current_dashboard_process(listener_pid, dashboard_py, workspace_dir, workspace_fingerprint):
            print(
                f"  Port {DASHBOARD_PORT} is already served by this workspace dashboard, "
                "reusing existing dashboard"
            )
            return

        print(
            f"  Port {DASHBOARD_PORT} is occupied by another process (PID {listener_pid}), "
            "restarting dashboard for current workspace"
        )
        if not terminate_process(listener_pid):
            print(
                f"  [ERROR] Failed to stop conflicting process on port {DASHBOARD_PORT} "
                f"(PID {listener_pid})"
            )
            sys.exit(1)

    cmd = [
        PYTHON_EXE,
        "-m",
        "streamlit",
        "run",
        dashboard_py,
        "--server.port",
        str(DASHBOARD_PORT),
        "--browser.serverAddress",
        "localhost",
        "--",
        f"--workspace-dir={workspace_dir}",
        f"--workspace-fingerprint={workspace_fingerprint}",
    ]
    print(f"  Command: {' '.join(cmd)}")
    subprocess.run(cmd)


if __name__ == "__main__":
    os.chdir(BASE_DIR)

    skip_dl = "--skip-dl" in sys.argv
    skip_bt = "--skip-bt" in sys.argv
    skip_signal = "--skip-signal" in sys.argv
    run_wfv = "--wfv" in sys.argv
    dry_run = "--dry-run" in sys.argv
    xq_dry_run = "--xq-dry-run" in sys.argv
    xq_sync = "--xq-sync" in sys.argv
    intraday = "--intraday" in sys.argv
    no_dashboard = "--no-dashboard" in sys.argv
    setup_webhook = "--setup-webhook" in sys.argv
    setup_xq = "--setup-xq" in sys.argv

    if setup_webhook:
        run_step("step4_daily_signal.py", ["--setup-webhook"])
        sys.exit(0)

    if setup_xq:
        run_step("step4_daily_signal.py", ["--setup-xq"])
        sys.exit(0)

    print("\n" + "=" * 60)
    print("  Fixed pipeline order: download -> backtest -> feishu")
    print(f"  Python: {PYTHON_EXE}")
    print("=" * 60)

    if not skip_dl:
        run_step("step1_data_download.py")

    if not skip_bt:
        wfv_args = ["--wfv"] if run_wfv else []
        run_step("step2_backtest.py", wfv_args)

    if not skip_signal:
        signal_args: list[str] = []
        if dry_run:
            signal_args.append("--dry-run")
        if xq_dry_run:
            signal_args.append("--xq-dry-run")
        if xq_sync:
            signal_args.append("--xq-sync")
        if intraday:
            signal_args.append("--intraday")
        if not skip_dl and not skip_bt:
            signal_args.append("--skip-refresh")
        run_step("step4_daily_signal.py", signal_args)

    if not no_dashboard:
        launch_dashboard()
