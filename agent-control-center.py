#!/usr/bin/env python3
"""Local, read-only view of explicitly reported agent workflow events."""
import argparse
import datetime as dt
import fcntl
import json
import secrets
import hmac
import os
from pathlib import Path
import stat
from telemetry import collect
from source_discovery import DiscoverySources
from usage import load_rates, usage_view
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROLES = ("dot", "claude", "codex", "hermes")
STATUSES = ("queued", "running", "blocked", "review", "done", "failed")
DEFAULT = Path.home() / ".local/state/agent-control-center/events.jsonl"
MAX_FILE = 256 * 1024
MAX_LINE = 4096
MAX_EVENTS = 100

def clean(value, size):
    if not isinstance(value, str) or not value.strip() or len(value) > size:
        raise ValueError(f"Expected nonempty text up to {size} characters")
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError("Control characters are not allowed")
    return value.strip()

def record(path, role, task, status, branch, note=""):
    if role not in ROLES or status not in STATUSES:
        raise ValueError("Invalid role or status")
    event = {"role": role, "task": clean(task, 160), "branch": clean(branch, 120),
             "status": status, "note": clean(note, 256) if note else "",
             "timestamp": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    line = (json.dumps(event, ensure_ascii=False) + "\n").encode()
    if len(line) > MAX_LINE:
        raise ValueError("Event too large")
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_APPEND | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, "ab") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("State must be a regular file")
        os.fchmod(stream.fileno(), 0o600)
        fcntl.flock(stream, fcntl.LOCK_EX)
        stream.write(line)
        stream.flush()
    return event

def read_state(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return {"events": [], "latest": {}, "truncated": False}
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("State must be a regular file")
        fcntl.flock(stream, fcntl.LOCK_SH)
        truncated = info.st_size > MAX_FILE
        if truncated:
            start=info.st_size-MAX_FILE
            stream.seek(start-1)
            if stream.read(1)!=b"\n":
                stream.readline()
        lines = stream.read(MAX_FILE).splitlines()
    result = []
    for line in lines:
        if len(line) > MAX_LINE:
            continue
        try:
            e = json.loads(line)
            if not isinstance(e, dict) or e.get("role") not in ROLES or e.get("status") not in STATUSES:
                continue
            e = {k: clean(e[k], size) for k, size in (("role",20),("task",160),("branch",120),
                   ("status",20),("timestamp",50))} | {"note": clean(e.get("note"),256) if e.get("note") else ""}
            dt.datetime.fromisoformat(e["timestamp"])
            result.append(e)
        except (ValueError, KeyError, TypeError, UnicodeError, RecursionError):
            continue
    return {"events": result[-MAX_EVENTS:], "latest": {e["role"]: e for e in result}, "truncated": truncated}

def handler(path, sources, token, rates=None):
    page = Path(__file__).with_suffix(".html").read_bytes()
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            allowed = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
            if self.headers.get("Host", "") not in allowed:
                self.send_error(403)
                return
            if self.path == "/":
                self.respond(page, "text/html; charset=utf-8")
            elif self.path == "/api/state":
                if not hmac.compare_digest(self.headers.get("Authorization", "").encode(), ("Bearer "+token).encode()):
                    self.send_error(401, "Local access token required")
                    return
                try:
                    if isinstance(sources, DiscoverySources):
                        selected, discovery_status = sources.snapshot()
                    else:
                        selected, discovery_status = (sources() if callable(sources) else sources), None
                    telemetry = collect(selected)
                    data = read_state(path) | {"telemetry": telemetry, "usage": usage_view(telemetry, rates or {})}
                    if discovery_status is not None:
                        data["discovery"] = discovery_status
                    self.respond(json.dumps(data).encode(), "application/json")
                except (OSError, ValueError):
                    self.send_error(500, "Could not read agent state")
            else:
                self.send_error(404)
        def respond(self, data, kind):
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(data)
        def log_message(self, *_):
            pass
    return Handler

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, default=DEFAULT)
    sub = parser.add_subparsers(dest="action", required=True)
    rec = sub.add_parser("record", help="Report a task status without sending chat content")
    run = sub.add_parser("run", help="Run explicit argv and report its result; no output captured")
    for p in (rec, run):
        p.add_argument("--role", choices=ROLES if p is rec else ROLES[1:], required=True)
        p.add_argument("--task", required=True)
        p.add_argument("--branch", default="-")
    rec.add_argument("--status", choices=STATUSES, required=True)
    rec.add_argument("--note", default="")
    run.add_argument("command", nargs=argparse.REMAINDER)
    serve = sub.add_parser("serve", help="Start a local read-only dashboard")
    serve.add_argument("--port", type=int, default=8766)
    serve.add_argument("--rates", type=Path, help="Optional JSON rate configuration, USD per million tokens")
    for provider in ("claude", "codex"):
        serve.add_argument("--"+provider+"-log", type=Path, action="append", default=[])
    serve.add_argument("--discover-workspace", type=Path, help="Opt in to exact-workspace session discovery")
    serve.add_argument("--claude-root", type=Path, default=Path.home()/".claude/projects")
    serve.add_argument("--codex-root", type=Path, default=Path.home()/".codex/sessions")
    serve.add_argument("--hermes-db", type=Path, action="append", default=[])
    args = parser.parse_args()
    try:
        if args.action == "record":
            record(args.state, args.role, args.task, args.status, args.branch, args.note)
            return 0
        if args.action == "run":
            cmd = args.command[1:] if args.command[:1] == ["--"] else args.command
            if not cmd:
                parser.error("run requires COMMAND after --")
            record(args.state, args.role, args.task, "running", args.branch)
            try:
                code = subprocess.run(cmd, check=False).returncode
            except KeyboardInterrupt:
                code = 130
            except OSError:
                code = 127
            record(args.state, args.role, args.task, "done" if code == 0 else "failed",
                   args.branch, f"Exit code {code}")
            return code if code >= 0 else 128-code
        if not 1024 <= args.port <= 65535:
            parser.error("port must be 1024–65535")
        rates=load_rates(args.rates)
        token = secrets.token_urlsafe(32)
        sources = {"claude":args.claude_log,"codex":args.codex_log,"hermes":args.hermes_db}
        if args.discover_workspace is not None:
            sources = DiscoverySources(sources, args.discover_workspace, {"claude":args.claude_root,"codex":args.codex_root})
        with ThreadingHTTPServer(("127.0.0.1", args.port), handler(args.state, sources, token, rates)) as server:
            print(f"http://127.0.0.1:{args.port}/#token={token}", flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        return 0
    except (ValueError, OSError) as exc:
        parser.exit(1, f"Error: {exc}\n")

if __name__ == "__main__":
    raise SystemExit(main())
