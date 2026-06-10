#!/usr/bin/env python3
"""
Local GitLab Container Registry network investigation app.

Python 3.9+ compatible, stdlib only.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import getpass
import html
import json
import os
import platform
import re
import select
import shutil
import socket
import subprocess
import sys
import tarfile
import threading
import time
import urllib.parse
from collections import deque
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple


BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
ARTIFACTS_DIR = BASE_DIR / "artifacts"
RUNS_DIR = ARTIFACTS_DIR / "runs"

RUNS: Dict[str, Dict[str, Any]] = {}
RUNS_LOCK = threading.Lock()

NETWORK_PROFILES = {"vpn", "office", "home", "isp"}
RUNTIMES = {"docker", "podman", "containerd"}
SAFE_HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,252}$")
EXTRA_BIN_PATHS = [
    "/opt/homebrew/bin",
    "/opt/homebrew/sbin",
    "/usr/local/bin",
    "/usr/local/sbin",
]


def utc_now() -> _dt.datetime:
    return _dt.datetime.now(tz=_dt.timezone.utc)


def utc_iso() -> str:
    return utc_now().isoformat(timespec="seconds").replace("+00:00", "Z")


def slugify(value: str, fallback: str = "value") -> str:
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "-", value.strip()).strip("-")
    return slug[:80] or fallback


def ensure_dirs() -> None:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)


def app_env() -> Dict[str, str]:
    env = os.environ.copy()
    current_path = env.get("PATH", "")
    prepend = os.pathsep.join(p for p in EXTRA_BIN_PATHS if Path(p).exists())
    if prepend:
        env["PATH"] = prepend + os.pathsep + current_path
    return env


def which(name: str) -> Optional[str]:
    found = shutil.which(name, path=app_env().get("PATH"))
    if found:
        return found
    for directory in EXTRA_BIN_PATHS:
        candidate = Path(directory) / name
        if candidate.exists() and os.access(str(candidate), os.X_OK):
            return str(candidate)
    return None


def detect_shell() -> Dict[str, str]:
    shell_path = os.environ.get("SHELL", "").strip()
    shell_name = Path(shell_path).name if shell_path else "unknown"
    return {"path": shell_path or "unknown", "name": shell_name or "unknown"}


def mtr_install_commands_for_shell() -> List[str]:
    shell_name = detect_shell()["name"]
    commands = ["echo \"$SHELL\"", "brew install mtr"]
    if shell_name == "zsh":
        commands.extend(
            [
                "echo 'export PATH=\"/opt/homebrew/sbin:/usr/local/sbin:$PATH\"' >> ~/.zshrc",
                "source ~/.zshrc",
            ]
        )
    elif shell_name == "bash":
        commands.extend(
            [
                'if [ "$(uname)" = "Darwin" ]; then PROFILE="$HOME/.bash_profile"; else PROFILE="$HOME/.bashrc"; fi',
                "echo 'export PATH=\"/opt/homebrew/sbin:/usr/local/sbin:$PATH\"' >> \"$PROFILE\"",
                ". \"$PROFILE\"",
            ]
        )
    elif shell_name == "fish":
        commands.append("fish_add_path /opt/homebrew/sbin /usr/local/sbin")
    elif shell_name in {"csh", "tcsh"}:
        commands.extend(
            [
                "echo 'setenv PATH /opt/homebrew/sbin:/usr/local/sbin:$PATH' >> ~/.cshrc",
                "source ~/.cshrc",
            ]
        )
    else:
        commands.extend(
            [
                "echo 'export PATH=\"/opt/homebrew/sbin:/usr/local/sbin:$PATH\"' >> ~/.profile",
                ". ~/.profile",
            ]
        )
    return commands


def detect_mtr() -> Dict[str, Any]:
    path = which("mtr")
    result: Dict[str, Any] = {
        "installed": bool(path),
        "path": path,
        "version": None,
        "detected_shell": detect_shell(),
        "install_commands": mtr_install_commands_for_shell(),
        "linux_install_commands": [
            "sudo apt-get update && sudo apt-get install -y mtr-tiny",
            "sudo yum install -y mtr",
        ],
    }
    if path:
        try:
            completed = subprocess.run(
                [path, "--version"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                timeout=5,
                env=app_env(),
            )
            result["version"] = completed.stdout.strip().splitlines()[0] if completed.stdout.strip() else None
        except Exception as exc:  # pragma: no cover - defensive status only
            result["version_error"] = str(exc)
    return result


def preflight() -> Dict[str, Any]:
    runtime_status = {
        "docker": {"installed": bool(which("docker")), "path": which("docker")},
        "podman": {"installed": bool(which("podman")), "path": which("podman")},
        "containerd": {"installed": bool(which("ctr")), "path": which("ctr")},
    }
    tools = {name: {"installed": bool(which(name)), "path": which(name)} for name in ["dig", "curl", "ping", "traceroute"]}
    tools["mtr"] = detect_mtr()
    return {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "detected_shell": detect_shell(),
        "tools": tools,
        "runtimes": runtime_status,
        "artifacts_dir": str(ARTIFACTS_DIR),
    }


def normalize_host(raw_value: str) -> Tuple[str, str]:
    value = raw_value.strip()
    if not value:
        raise ValueError("REGISTRY_HOST is required")
    if "://" in value:
        parsed = urllib.parse.urlparse(value)
        value = parsed.netloc
    value = value.strip().strip("/")
    if "/" in value or " " in value or "\n" in value or "\t" in value:
        raise ValueError("Host must be a hostname or host:port, not a URL path")
    if not SAFE_HOST_RE.match(value):
        raise ValueError("Host contains unsupported characters")
    host_for_network = value
    if value.count(":") == 1:
        name, port = value.rsplit(":", 1)
        if port.isdigit():
            host_for_network = name
    return value, host_for_network


def validate_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    image = str(payload.get("image", "")).strip()
    if not image or "\n" in image or "\r" in image:
        raise ValueError("IMAGE is required and must be one line")

    registry_host, registry_host_for_network = normalize_host(str(payload.get("registry_host", "")))

    gitlab_host_raw = str(payload.get("gitlab_host", "gitlab.com")).strip() or "gitlab.com"
    gitlab_host, gitlab_host_for_network = normalize_host(gitlab_host_raw)

    network_profile = str(payload.get("network_profile", "")).strip().lower()
    if network_profile not in NETWORK_PROFILES:
        raise ValueError("Network profile must be one of: VPN, office, home, ISP")

    tested_username = str(payload.get("tested_username", "")).strip()
    if not tested_username:
        raise ValueError("Username is required")

    runtime = str(payload.get("runtime", "")).strip().lower()
    if runtime not in RUNTIMES:
        raise ValueError("Runtime must be Docker, Podman, or containerd")

    def int_field(name: str, default: int, minimum: int, maximum: int) -> int:
        raw = payload.get(name, default)
        try:
            value = int(raw)
        except (TypeError, ValueError):
            value = default
        return max(minimum, min(maximum, value))

    return {
        "image": image,
        "registry_host": registry_host,
        "registry_host_for_network": registry_host_for_network,
        "gitlab_host": gitlab_host,
        "gitlab_host_for_network": gitlab_host_for_network,
        "network_profile": network_profile,
        "tested_username": tested_username,
        "runtime": runtime,
        "notes": str(payload.get("notes", "")).strip(),
        "ping_count": int_field("ping_count", 100, 5, 500),
        "mtr_count": int_field("mtr_count", 100, 5, 500),
        "curl_repeats": int_field("curl_repeats", 5, 1, 50),
        "pull_timeout_seconds": int_field("pull_timeout_seconds", 900, 30, 7200),
    }


def public_run(run: Dict[str, Any]) -> Dict[str, Any]:
    keys = [
        "id",
        "status",
        "created_at",
        "started_at",
        "finished_at",
        "error",
        "params",
        "run_dir",
        "archive_path",
        "summary_path",
        "current_step",
    ]
    data = {key: run.get(key) for key in keys if key in run}
    data["commands"] = run.get("commands", [])
    data["tail"] = list(run.get("tail", []))[-200:]
    return data


def update_run(run_id: str, **updates: Any) -> None:
    with RUNS_LOCK:
        RUNS[run_id].update(updates)


def add_tail(run_id: str, text: str) -> None:
    lines = text.replace("\r", "\n").splitlines()
    if not lines:
        return
    with RUNS_LOCK:
        tail = RUNS[run_id].setdefault("tail", deque(maxlen=300))
        for line in lines:
            if line.strip():
                tail.append(line[-2000:])


def save_json(path: Path, data: Dict[str, Any]) -> None:
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def shell_join(argv: Iterable[str]) -> str:
    return " ".join(sh_quote(arg) for arg in argv)


def sh_quote(arg: str) -> str:
    if re.match(r"^[A-Za-z0-9_@%+=:,./-]+$", arg):
        return arg
    return "'" + arg.replace("'", "'\"'\"'") + "'"


def write_environment_files(run_id: str, run_dir: Path, params: Dict[str, Any]) -> None:
    selected_env = {
        key: value
        for key, value in os.environ.items()
        if "proxy" in key.lower() or key.lower() in {"http_proxy", "https_proxy", "no_proxy"}
    }
    environment = {
        "captured_at_utc": utc_iso(),
        "local_user": getpass.getuser(),
        "hostname": socket.gethostname(),
        "platform": platform.platform(),
        "python": sys.version,
        "params": params,
        "proxy_environment": selected_env,
    }
    save_json(run_dir / "00-metadata.json", environment)
    lines = [
        "GitLab registry investigation environment",
        f"Captured UTC: {environment['captured_at_utc']}",
        f"Local user: {environment['local_user']}",
        f"Tested user: {params['tested_username']}",
        f"Hostname: {environment['hostname']}",
        f"Platform: {environment['platform']}",
        f"Python: {environment['python'].splitlines()[0]}",
        f"Network profile: {params['network_profile']}",
        f"Runtime: {params['runtime']}",
        f"Image: {params['image']}",
        f"Registry host: {params['registry_host']}",
        f"GitLab host: {params['gitlab_host']}",
        "",
        "Proxy-related environment variables:",
    ]
    if selected_env:
        lines.extend(f"{key}={value}" for key, value in sorted(selected_env.items()))
    else:
        lines.append("(none found)")
    if params.get("notes"):
        lines.extend(["", "Operator notes:", params["notes"]])
    (run_dir / "00-environment.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    add_tail(run_id, "Environment metadata captured")


def register_command(run_id: str, record: Dict[str, Any]) -> None:
    with RUNS_LOCK:
        RUNS[run_id].setdefault("commands", []).append(record)


def run_command(
    run_id: str,
    run_dir: Path,
    label: str,
    filename: str,
    argv: List[str],
    timeout_seconds: int = 180,
    allow_missing: bool = True,
) -> Dict[str, Any]:
    command_text = shell_join(argv)
    record: Dict[str, Any] = {
        "label": label,
        "filename": filename,
        "command": command_text,
        "started_at": utc_iso(),
        "finished_at": None,
        "duration_seconds": None,
        "exit_code": None,
        "timed_out": False,
        "skipped": False,
    }
    register_command(run_id, record)
    update_run(run_id, current_step=label)
    add_tail(run_id, f"$ {command_text}")

    log_path = run_dir / filename
    executable = argv[0]
    if not Path(executable).is_absolute():
        resolved = which(executable)
    else:
        resolved = executable if Path(executable).exists() else None

    started = time.monotonic()
    with log_path.open("w", encoding="utf-8", errors="replace") as log:
        log.write(f"# {label}\n")
        log.write(f"# Started UTC: {record['started_at']}\n")
        log.write(f"# Command: {command_text}\n\n")
        if not resolved:
            message = f"SKIPPED: executable not found: {executable}\n"
            log.write(message)
            record.update(
                {
                    "finished_at": utc_iso(),
                    "duration_seconds": round(time.monotonic() - started, 3),
                    "exit_code": None,
                    "skipped": True,
                }
            )
            add_tail(run_id, message.strip())
            if not allow_missing:
                raise RuntimeError(message.strip())
            return record

        real_argv = [resolved] + argv[1:]
        try:
            process = subprocess.Popen(
                real_argv,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                cwd=str(BASE_DIR),
                env=app_env(),
            )
            assert process.stdout is not None
            fd = process.stdout.fileno()
            try:
                os.set_blocking(fd, False)
            except AttributeError:  # pragma: no cover - Python 3.9 on Unix has it
                pass

            timed_out = False
            while True:
                if timeout_seconds and time.monotonic() - started > timeout_seconds:
                    timed_out = True
                    process.kill()
                    break
                ready, _, _ = select.select([fd], [], [], 0.5)
                if ready:
                    try:
                        chunk = os.read(fd, 4096)
                    except BlockingIOError:
                        chunk = b""
                    if chunk:
                        text = chunk.decode("utf-8", errors="replace")
                        log.write(text)
                        log.flush()
                        add_tail(run_id, text)
                    elif process.poll() is not None:
                        break
                if process.poll() is not None:
                    while True:
                        try:
                            chunk = os.read(fd, 4096)
                        except BlockingIOError:
                            break
                        if not chunk:
                            break
                        text = chunk.decode("utf-8", errors="replace")
                        log.write(text)
                        add_tail(run_id, text)
                    break

            if timed_out:
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
                timeout_message = f"\nTIMEOUT after {timeout_seconds} seconds\n"
                log.write(timeout_message)
                add_tail(run_id, timeout_message.strip())
                exit_code = None
            else:
                exit_code = process.wait(timeout=5)

            finished = utc_iso()
            duration = round(time.monotonic() - started, 3)
            log.write(f"\n# Finished UTC: {finished}\n")
            log.write(f"# Duration seconds: {duration}\n")
            log.write(f"# Exit code: {exit_code}\n")
            record.update(
                {
                    "finished_at": finished,
                    "duration_seconds": duration,
                    "exit_code": exit_code,
                    "timed_out": timed_out,
                }
            )
        except Exception as exc:
            finished = utc_iso()
            duration = round(time.monotonic() - started, 3)
            log.write(f"\nERROR: {exc}\n")
            log.write(f"# Finished UTC: {finished}\n")
            log.write(f"# Duration seconds: {duration}\n")
            record.update(
                {
                    "finished_at": finished,
                    "duration_seconds": duration,
                    "exit_code": None,
                    "error": str(exc),
                }
            )
            add_tail(run_id, f"ERROR in {label}: {exc}")
            if not allow_missing:
                raise
    return record


def write_dns_consistency(run_id: str, run_dir: Path, host: str, repeats: int) -> None:
    path = run_dir / "12-dns-consistency.txt"
    dig = which("dig")
    with path.open("w", encoding="utf-8", errors="replace") as handle:
        handle.write("# DNS consistency check\n")
        handle.write(f"# Host: {host}\n")
        handle.write(f"# Started UTC: {utc_iso()}\n\n")
        if not dig:
            handle.write("SKIPPED: dig executable not found\n")
            add_tail(run_id, "DNS consistency skipped: dig not found")
            return
        for index in range(repeats):
            stamp = utc_iso()
            try:
                completed = subprocess.run(
                    [dig, "+short", host],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    timeout=10,
                    env=app_env(),
                )
                output = completed.stdout.strip() or "(no answer)"
                handle.write(f"[{stamp}] attempt={index + 1} rc={completed.returncode}\n{output}\n\n")
                add_tail(run_id, f"DNS {host} attempt {index + 1}: rc={completed.returncode} {output}")
            except Exception as exc:
                handle.write(f"[{stamp}] attempt={index + 1} error={exc}\n\n")
                add_tail(run_id, f"DNS {host} attempt {index + 1}: {exc}")
            time.sleep(2)
        handle.write(f"# Finished UTC: {utc_iso()}\n")


def write_curl_timings(run_id: str, run_dir: Path, host: str, repeats: int) -> None:
    path = run_dir / "52-curl-registry-v2-timing-repeated.txt"
    curl = which("curl")
    url = f"https://{host}/v2/"
    timing_format = (
        "dns=%{time_namelookup} connect=%{time_connect} "
        "tls=%{time_appconnect} firstbyte=%{time_starttransfer} "
        "total=%{time_total} code=%{http_code}\\n"
    )
    with path.open("w", encoding="utf-8", errors="replace") as handle:
        handle.write("# Repeated curl timings\n")
        handle.write(f"# URL: {url}\n")
        handle.write(f"# Started UTC: {utc_iso()}\n\n")
        if not curl:
            handle.write("SKIPPED: curl executable not found\n")
            add_tail(run_id, "Repeated curl timings skipped: curl not found")
            return
        for index in range(repeats):
            stamp = utc_iso()
            argv = [
                curl,
                "-o",
                "/dev/null",
                "-sS",
                "--connect-timeout",
                "10",
                "-w",
                timing_format,
                url,
            ]
            try:
                completed = subprocess.run(
                    argv,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    timeout=30,
                    env=app_env(),
                )
                output = completed.stdout.strip() or "(no output)"
                handle.write(f"[{stamp}] attempt={index + 1} rc={completed.returncode} {output}\n")
                add_tail(run_id, f"curl timing {index + 1}: rc={completed.returncode} {output}")
            except Exception as exc:
                handle.write(f"[{stamp}] attempt={index + 1} error={exc}\n")
                add_tail(run_id, f"curl timing {index + 1}: {exc}")
            time.sleep(1)
        handle.write(f"\n# Finished UTC: {utc_iso()}\n")


def runtime_commands(runtime: str, image: str) -> List[Tuple[str, str, List[str], int, bool]]:
    if runtime == "docker":
        return [
            ("Docker version", "01-runtime-version.txt", ["docker", "version"], 60, True),
            ("Docker info", "02-runtime-info.txt", ["docker", "info"], 60, True),
            ("Docker image pull", "60-image-pull.txt", ["docker", "--debug", "pull", image], 900, False),
        ]
    if runtime == "podman":
        return [
            ("Podman version", "01-runtime-version.txt", ["podman", "version"], 60, True),
            ("Podman info", "02-runtime-info.txt", ["podman", "info"], 60, True),
            ("Podman image pull", "60-image-pull.txt", ["podman", "--log-level=debug", "pull", image], 900, False),
        ]
    return [
        ("containerd ctr version", "01-runtime-version.txt", ["ctr", "version"], 60, True),
        ("containerd plugins", "02-runtime-info.txt", ["ctr", "plugins", "ls"], 60, True),
        ("containerd image pull", "60-image-pull.txt", ["ctr", "images", "pull", image], 900, False),
    ]


def write_summary(run: Dict[str, Any], run_dir: Path) -> Path:
    params = run["params"]
    commands = run.get("commands", [])
    failures = [
        command
        for command in commands
        if command.get("timed_out") or (command.get("exit_code") not in (0, None) and not command.get("skipped"))
    ]
    skipped = [command for command in commands if command.get("skipped")]

    lines = [
        "# GitLab Container Registry investigation summary",
        "",
        f"- Run ID: `{run['id']}`",
        f"- Status: `{run['status']}`",
        f"- Started UTC: `{run.get('started_at')}`",
        f"- Finished UTC: `{run.get('finished_at')}`",
        f"- Tested user: `{params['tested_username']}`",
        f"- Network profile: `{params['network_profile']}`",
        f"- Runtime: `{params['runtime']}`",
        f"- Image: `{params['image']}`",
        f"- Registry host: `{params['registry_host']}`",
        f"- GitLab host: `{params['gitlab_host']}`",
        "",
        "## Command results",
        "",
        "| Step | Exit | Duration | Log |",
        "| --- | ---: | ---: | --- |",
    ]
    for command in commands:
        exit_code = "skipped" if command.get("skipped") else command.get("exit_code")
        if command.get("timed_out"):
            exit_code = "timeout"
        duration = command.get("duration_seconds")
        lines.append(
            f"| {command.get('label')} | {exit_code} | {duration} | `{command.get('filename')}` |"
        )

    lines.extend(["", "## Initial interpretation checklist", ""])
    if failures:
        lines.append("- One or more diagnostic commands returned non-zero or timed out. Review their logs first.")
    else:
        lines.append("- No command failure was recorded by the collector. Review latency, DNS timing, packet loss, and pull duration in logs.")
    if skipped:
        lines.append("- Some commands were skipped because tools were missing. Install missing tools and rerun if those results are needed.")
    lines.extend(
        [
            "- `401 Unauthorized` from `https://REGISTRY_HOST/v2/` is expected when unauthenticated and usually means TCP/TLS connectivity works.",
            "- Compare this summary with a run from an unaffected user on the same network and with a run from the same user on another network.",
            "- Attach the generated `.tar.gz` archive to Jira together with any proxy, firewall, VPN, or endpoint-security logs for the same UTC timestamps.",
        ]
    )
    if params.get("notes"):
        lines.extend(["", "## Operator notes", "", params["notes"]])

    path = run_dir / "summary.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def package_run(run_id: str, run_dir: Path) -> Path:
    archive_path = ARTIFACTS_DIR / f"{run_id}.tar.gz"
    with tarfile.open(archive_path, "w:gz") as archive:
        archive.add(run_dir, arcname=run_id)
    return archive_path


def run_diagnostics(run_id: str) -> None:
    with RUNS_LOCK:
        run = RUNS[run_id]
        params = run["params"]
        run_dir = Path(run["run_dir"])
    try:
        update_run(run_id, status="running", started_at=utc_iso(), current_step="preflight")
        write_environment_files(run_id, run_dir, params)

        mtr_status = detect_mtr()
        save_json(run_dir / "00-preflight.json", preflight())
        if not mtr_status["installed"]:
            raise RuntimeError("mtr is not installed. Install it first, then rerun the test.")

        runtime = params["runtime"]
        runtime_path = which("ctr" if runtime == "containerd" else runtime)
        if not runtime_path:
            raise RuntimeError(f"Selected runtime executable is not installed or not in PATH: {runtime}")

        run_command(run_id, run_dir, "Proxy settings (macOS)", "03-scutil-proxy.txt", ["scutil", "--proxy"], 30, True)
        run_command(run_id, run_dir, "Network interfaces (ifconfig)", "04-ifconfig.txt", ["ifconfig"], 30, True)
        run_command(run_id, run_dir, "Routing table (netstat)", "05-netstat-rn.txt", ["netstat", "-rn"], 30, True)
        run_command(
            run_id,
            run_dir,
            "Route to registry host",
            "06-route-registry.txt",
            ["route", "get", params["registry_host_for_network"]],
            30,
            True,
        )

        for label, filename, argv, timeout, allow_missing in runtime_commands(runtime, params["image"])[:2]:
            run_command(run_id, run_dir, label, filename, argv, timeout, allow_missing)

        run_command(
            run_id,
            run_dir,
            "DNS default resolver",
            "10-dns-registry-default.txt",
            ["dig", params["registry_host_for_network"], "+stats"],
            30,
            True,
        )
        run_command(
            run_id,
            run_dir,
            "DNS Cloudflare resolver",
            "10-dns-registry-cloudflare.txt",
            ["dig", "@1.1.1.1", params["registry_host_for_network"], "+stats"],
            30,
            True,
        )
        run_command(
            run_id,
            run_dir,
            "DNS Google resolver",
            "10-dns-registry-google.txt",
            ["dig", "@8.8.8.8", params["registry_host_for_network"], "+stats"],
            30,
            True,
        )
        write_dns_consistency(run_id, run_dir, params["registry_host_for_network"], 10)

        pull_label, pull_filename, pull_argv, _, pull_allow_missing = runtime_commands(runtime, params["image"])[2]
        run_command(
            run_id,
            run_dir,
            pull_label,
            pull_filename,
            pull_argv,
            params["pull_timeout_seconds"],
            pull_allow_missing,
        )

        run_command(
            run_id,
            run_dir,
            "Ping registry host",
            "20-ping-registry.txt",
            ["ping", "-c", str(params["ping_count"]), params["registry_host_for_network"]],
            params["ping_count"] + 30,
            True,
        )
        run_command(
            run_id,
            run_dir,
            "Ping GitLab host",
            "21-ping-gitlab.txt",
            ["ping", "-c", str(params["ping_count"]), params["gitlab_host_for_network"]],
            params["ping_count"] + 30,
            True,
        )
        run_command(
            run_id,
            run_dir,
            "Traceroute registry host",
            "30-traceroute-registry.txt",
            ["traceroute", params["registry_host_for_network"]],
            180,
            True,
        )
        run_command(
            run_id,
            run_dir,
            "Traceroute GitLab host",
            "31-traceroute-gitlab.txt",
            ["traceroute", params["gitlab_host_for_network"]],
            180,
            True,
        )
        mtr_path = str(mtr_status["path"])
        run_command(
            run_id,
            run_dir,
            "MTR registry host",
            "40-mtr-registry.txt",
            [mtr_path, "-rwzc", str(params["mtr_count"]), params["registry_host_for_network"]],
            params["mtr_count"] + 60,
            False,
        )
        run_command(
            run_id,
            run_dir,
            "MTR GitLab host",
            "41-mtr-gitlab.txt",
            [mtr_path, "-rwzc", str(params["mtr_count"]), params["gitlab_host_for_network"]],
            params["mtr_count"] + 60,
            False,
        )
        run_command(
            run_id,
            run_dir,
            "curl registry /v2/ HEAD",
            "50-curl-registry-v2-head.txt",
            ["curl", "-vkI", "--connect-timeout", "10", f"https://{params['registry_host']}/v2/"],
            45,
            True,
        )
        run_command(
            run_id,
            run_dir,
            "curl registry /v2/ timing",
            "51-curl-registry-v2-timing.txt",
            [
                "curl",
                "-o",
                "/dev/null",
                "-sS",
                "--connect-timeout",
                "10",
                "-w",
                "dns=%{time_namelookup} connect=%{time_connect} tls=%{time_appconnect} firstbyte=%{time_starttransfer} total=%{time_total} code=%{http_code}\\n",
                f"https://{params['registry_host']}/v2/",
            ],
            45,
            True,
        )
        write_curl_timings(run_id, run_dir, params["registry_host"], params["curl_repeats"])

        update_run(run_id, status="completed", finished_at=utc_iso(), current_step="packaging")
        with RUNS_LOCK:
            run_snapshot = dict(RUNS[run_id])
        summary_path = write_summary(run_snapshot, run_dir)
        archive_path = package_run(run_id, run_dir)
        update_run(
            run_id,
            summary_path=str(summary_path),
            archive_path=str(archive_path),
            current_step="completed",
        )
        save_json(run_dir / "manifest.json", public_run(RUNS[run_id]))
        add_tail(run_id, f"Completed. Archive: {archive_path}")
    except Exception as exc:
        update_run(run_id, status="failed", error=str(exc), finished_at=utc_iso(), current_step="failed")
        add_tail(run_id, f"FAILED: {exc}")
        with RUNS_LOCK:
            run_snapshot = dict(RUNS[run_id])
        try:
            summary_path = write_summary(run_snapshot, run_dir)
            archive_path = package_run(run_id, run_dir)
            update_run(run_id, summary_path=str(summary_path), archive_path=str(archive_path))
            save_json(run_dir / "manifest.json", public_run(RUNS[run_id]))
        except Exception as package_exc:  # pragma: no cover - final fallback
            add_tail(run_id, f"Could not write summary/archive: {package_exc}")


def create_run(params: Dict[str, Any]) -> Dict[str, Any]:
    ensure_dirs()
    stamp = utc_now().strftime("%Y%m%dT%H%M%SZ")
    base_id = "-".join(
        [
            stamp,
            slugify(params["tested_username"], "user"),
            slugify(params["network_profile"], "network"),
            slugify(params["runtime"], "runtime"),
        ]
    )
    run_id = base_id
    index = 2
    while (RUNS_DIR / run_id).exists():
        run_id = f"{base_id}-{index}"
        index += 1
    run_dir = RUNS_DIR / run_id
    run_dir.mkdir(parents=True, exist_ok=False)

    run = {
        "id": run_id,
        "status": "queued",
        "created_at": utc_iso(),
        "params": params,
        "run_dir": str(run_dir),
        "commands": [],
        "tail": deque(maxlen=300),
        "current_step": "queued",
    }
    with RUNS_LOCK:
        RUNS[run_id] = run
    save_json(run_dir / "input.json", params)
    thread = threading.Thread(target=run_diagnostics, args=(run_id,), daemon=True)
    thread.start()
    return public_run(run)


class AppHandler(BaseHTTPRequestHandler):
    server_version = "GitLabRegistryInvestigator/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), fmt % args))

    def send_json(self, data: Any, status: int = 200) -> None:
        body = json.dumps(data, indent=2, sort_keys=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_text(self, text: str, status: int = 200, content_type: str = "text/plain; charset=utf-8") -> None:
        body = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 - http.server API
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path == "/":
            return self.serve_static_file(STATIC_DIR / "index.html", "text/html; charset=utf-8")
        if path == "/api/preflight":
            return self.send_json(preflight())
        if path == "/api/runs":
            with RUNS_LOCK:
                runs = [public_run(run) for run in RUNS.values()]
            runs.sort(key=lambda item: item.get("created_at") or "", reverse=True)
            return self.send_json(runs)
        if path.startswith("/api/runs/") and path.endswith("/download"):
            run_id = path.split("/")[3]
            with RUNS_LOCK:
                run = RUNS.get(run_id)
            if not run or not run.get("archive_path"):
                return self.send_json({"error": "archive not found"}, HTTPStatus.NOT_FOUND)
            return self.serve_download(Path(run["archive_path"]))
        if path.startswith("/api/runs/"):
            run_id = path.split("/")[3]
            with RUNS_LOCK:
                run = RUNS.get(run_id)
            if not run:
                return self.send_json({"error": "run not found"}, HTTPStatus.NOT_FOUND)
            return self.send_json(public_run(run))
        if path.startswith("/static/"):
            requested = STATIC_DIR / path.removeprefix("/static/")
            if not requested.resolve().is_relative_to(STATIC_DIR.resolve()):
                return self.send_text("Forbidden", HTTPStatus.FORBIDDEN)
            content_type = "text/css; charset=utf-8" if requested.suffix == ".css" else "application/javascript; charset=utf-8"
            return self.serve_static_file(requested, content_type)
        return self.send_text("Not found", HTTPStatus.NOT_FOUND)

    def do_HEAD(self) -> None:  # noqa: N802 - http.server API
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path == "/":
            return self.serve_static_headers(STATIC_DIR / "index.html", "text/html; charset=utf-8")
        if path.startswith("/static/"):
            requested = STATIC_DIR / path.removeprefix("/static/")
            if not requested.resolve().is_relative_to(STATIC_DIR.resolve()):
                self.send_response(HTTPStatus.FORBIDDEN)
                self.end_headers()
                return
            content_type = "text/css; charset=utf-8" if requested.suffix == ".css" else "application/javascript; charset=utf-8"
            return self.serve_static_headers(requested, content_type)
        self.send_response(HTTPStatus.NOT_FOUND)
        self.end_headers()

    def do_POST(self) -> None:  # noqa: N802 - http.server API
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/api/runs":
            return self.send_json({"error": "not found"}, HTTPStatus.NOT_FOUND)
        length = int(self.headers.get("Content-Length", "0"))
        if length > 64 * 1024:
            return self.send_json({"error": "request too large"}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            params = validate_payload(payload)
            mtr_status = detect_mtr()
            if not mtr_status["installed"]:
                return self.send_json(
                    {
                        "error": "mtr is required before diagnostics can run",
                        "mtr": mtr_status,
                    },
                    HTTPStatus.PRECONDITION_REQUIRED,
                )
            created = create_run(params)
            return self.send_json(created, HTTPStatus.CREATED)
        except ValueError as exc:
            return self.send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
        except Exception as exc:
            return self.send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def serve_static_file(self, path: Path, content_type: str) -> None:
        if not path.exists() or not path.is_file():
            return self.send_text("Not found", HTTPStatus.NOT_FOUND)
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def serve_static_headers(self, path: Path, content_type: str) -> None:
        if not path.exists() or not path.is_file():
            self.send_response(HTTPStatus.NOT_FOUND)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(path.stat().st_size))
        self.end_headers()

    def serve_download(self, path: Path) -> None:
        if not path.exists() or not path.is_file():
            return self.send_json({"error": "file not found"}, HTTPStatus.NOT_FOUND)
        body = path.read_bytes()
        safe_name = html.escape(path.name)
        self.send_response(200)
        self.send_header("Content-Type", "application/gzip")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Disposition", f'attachment; filename="{safe_name}"')
        self.end_headers()
        self.wfile.write(body)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the local GitLab registry investigation web app")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()

    if sys.version_info < (3, 9):
        print("Python 3.9 or newer is required.", file=sys.stderr)
        return 2

    ensure_dirs()
    server = ThreadingHTTPServer((args.host, args.port), AppHandler)
    url = f"http://{args.host}:{args.port}/"
    print(f"GitLab registry investigation app listening on {url}")
    print(f"Artifacts will be written to {ARTIFACTS_DIR}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping server...")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
