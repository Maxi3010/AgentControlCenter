"""Bounded opt-in local source discovery; headers are never returned."""
import json
import os
import stat
import threading
import time
from dataclasses import dataclass
from pathlib import Path

MAX_ENTRIES = 3000
MAX_DEPTH = 10
MAX_CANDIDATES = 1000
MAX_HEADER = 65536
MAX_HEADER_LINES = 16
MAX_SESSIONS = 5
CACHE_TTL = 10
FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK

def _dir(path):
    """Open each absolute path component without following symlinks."""
    fd = os.open("/", FLAGS | os.O_DIRECTORY)
    try:
        for part in Path(os.path.abspath(path)).parts[1:]:
            next_fd = os.open(part, FLAGS | os.O_DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        return fd
    except BaseException:
        os.close(fd)
        raise

def open_regular(path):
    path = Path(os.path.abspath(Path(path).expanduser()))
    parent = _dir(path.parent)
    try:
        fd = os.open(path.name, FLAGS, dir_fd=parent)
    finally:
        os.close(parent)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("Source unavailable")
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise

@dataclass(frozen=True)
class Discovered:
    path: Path
    workspace: Path
    provider: str

def _matches(stream, workspace, provider):
    # Inspect only the bounded initial records, never use filenames as workspace evidence.
    head = stream.read(MAX_HEADER)
    stream.seek(0)
    for raw in head.split(b"\n", MAX_HEADER_LINES)[:MAX_HEADER_LINES]:
        try:
            obj = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        if not isinstance(obj, dict):
            continue
        if provider == "claude":
            cwd = obj.get("cwd")
        elif obj.get("type") == "session_meta" and isinstance(obj.get("payload"), dict):
            cwd = obj["payload"].get("cwd")
        else:
            continue
        if isinstance(cwd, str):
            # Do not resolve untrusted cwd strings or perform filesystem reads for them.
            return cwd == str(workspace)
    return False

def open_verified(source):
    stream = open_regular(source.path)
    try:
        if not _matches(stream, source.workspace, source.provider):
            raise ValueError("Source unavailable")
        return stream
    except BaseException:
        stream.close()
        raise

def discover(root, workspace, provider, limit=MAX_SESSIONS, status=None):
    if provider not in ("claude", "codex") or limit < 1:
        return []
    root = Path(os.path.abspath(Path(root).expanduser()))
    workspace = Path(os.path.abspath(Path(workspace).expanduser()))
    budget = [MAX_ENTRIES, MAX_CANDIDATES]
    scored = []
    def walk(fd, path, depth):
        try:
            with os.scandir(fd) as entries:
                bounded = []
                for entry in entries:
                    if budget[0] <= 0:
                        if status is not None: status["partial"] = True
                        break
                    budget[0] -= 1
                    try:
                        bounded.append((entry.stat(follow_symlinks=False).st_mtime_ns, entry))
                    except OSError:
                        continue
                for _, entry in sorted(bounded, key=lambda item: item[0], reverse=True):
                    if budget[1] <= 0:
                        if status is not None: status["partial"] = True
                        return
                    try:
                        if depth >= MAX_DEPTH and entry.is_dir(follow_symlinks=False):
                            if status is not None: status["partial"] = True
                        elif depth < MAX_DEPTH and entry.is_dir(follow_symlinks=False):
                            child = os.open(entry.name, FLAGS | os.O_DIRECTORY, dir_fd=fd)
                            try:
                                walk(child, path / entry.name, depth + 1)
                            finally:
                                os.close(child)
                        elif entry.name.endswith(".jsonl") and entry.is_file(follow_symlinks=False):
                            budget[1] -= 1
                            source = Discovered(path / entry.name, workspace, provider)
                            with open_verified(source) as stream:
                                info = os.fstat(stream.fileno())
                                scored.append((info.st_mtime_ns, info.st_dev, info.st_ino, source))
                    except (OSError, ValueError, RecursionError):
                        continue
        except OSError:
            pass
    try:
        fd = _dir(root)
        try:
            walk(fd, root, 0)
        finally:
            os.close(fd)
    except OSError:
        return []
    scored.sort(key=lambda item: item[0], reverse=True)
    result, seen = [], set()
    for _, dev, inode, source in scored:
        if (dev, inode) not in seen:
            seen.add((dev, inode))
            result.append(source)
            if len(result) >= min(limit, MAX_SESSIONS):
                break
    return result

class DiscoverySources:
    def __init__(self, explicit, workspace, roots):
        self.explicit = explicit
        self.workspace = Path(workspace).expanduser().resolve(strict=True)
        if not self.workspace.is_dir():
            raise ValueError("Discovery workspace must be a directory")
        self.roots = roots
        self._lock = threading.Lock()
        self._expires = 0
        self._cached = {}
        self.status = {}

    def __call__(self):
        return self.snapshot()[0]

    def snapshot(self):
        with self._lock:
            now = time.monotonic()
            if now >= self._expires:
                self.status = {p: {"partial": False} for p in self.roots}
                self._cached = {p: discover(root, self.workspace, p, status=self.status[p]) for p, root in self.roots.items()}
                self._expires = time.monotonic() + CACHE_TTL
            merged = {}
            for provider, paths in self.explicit.items():
                seen = set()
                selected = []
                for item in [*paths, *self._cached.get(provider, [])]:
                    path = item.path if isinstance(item, Discovered) else item
                    key = os.path.abspath(Path(path).expanduser())
                    try:
                        with open_regular(key) as stream:
                            info = os.fstat(stream.fileno())
                            key = (info.st_dev, info.st_ino)
                    except (OSError, ValueError):
                        pass
                    if key not in seen:
                        seen.add(key)
                        selected.append(item)
                    if len(selected) >= 12:
                        break
                merged[provider] = selected
            return merged, {provider: dict(status) for provider,status in self.status.items()}
