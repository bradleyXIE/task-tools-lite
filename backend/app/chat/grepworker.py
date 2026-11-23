"""Grep of the review chat, executed in a child process: ``python -m app.chat.grepworker``.

Why a child process: Python's `re` keeps the GIL while it matches, so a pathological pattern such as ``(a+)+$`` run in
a thread of the API process freezes every request, and no timeout can stop a thread. The parent (app.chat.tools)
writes one JSON request to stdin, waits at most FILE_TIMEOUT seconds and kills the process group when the search
has not finished. The child also limits its own CPU time, so it cannot outlive a crashed parent for long.

stdin : {"args": <Grep arguments>, "root": <resolved search root>, "wd": <resolved task workdir>, "seconds": <budget>}
stdout: {"ok": true, "text": <result>} or {"ok": false, "error": <message>}

The module also holds the file walk that Glob shares with Grep. It imports only the standard library and
app.tools.sdk.fs, so starting the child is cheap.
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
import stat
import sys
import time
from pathlib import Path

from app.tools.sdk import fs

MAX_WALK_FILES = 50_000
MAX_SCAN_BYTES = 8 * 1024 * 1024
MAX_BRACES = 64  # alternatives a `{a,b}` glob may expand to
PARTIAL = "\n... [search stopped early: limit reached; results are partial] ...\n"


class SearchError(Exception):
    """The request itself is wrong (bad regex, glob that expands to too many alternatives)."""


def expand_braces(glob: str, limit: int = MAX_BRACES) -> list[str]:
    """`a{b,c}d` -> [abd, acd]. Stops with SearchError instead of expanding more than `limit` alternatives
    (`{a,b}` repeated 40 times would otherwise build a trillion strings)."""
    out: list[str] = []
    todo = [glob]
    while todo:
        cur = todo.pop(0)
        m = re.search(r"\{([^{}]*)\}", cur)
        if m is None:
            out.append(cur)
        else:
            todo = [cur[: m.start()] + alt + cur[m.end():] for alt in m.group(1).split(",")] + todo
        if len(out) + len(todo) > limit:  # every pending item yields at least one result
            raise SearchError(f"Glob has too many {{a,b}} alternatives (limit {limit}); use a simpler pattern")
    return out


def list_files(root: Path, seconds: float) -> tuple[list[tuple[str, os.stat_result]], bool]:
    """Regular files below `root` (a directory or one file), sorted, never through symlinks.

    Symlinked files, FIFOs, sockets and devices are skipped (os.walk does not descend into symlinked directories);
    ``partial`` is True when the file-count or time limit ended the walk."""
    if not root.is_dir():
        st = os.lstat(root)
        return ([(str(root), st)] if stat.S_ISREG(st.st_mode) else []), False
    deadline, out = time.monotonic() + seconds, []
    for dp, dns, fns in os.walk(root):
        dns[:] = sorted(d for d in dns if d not in fs.SKIP_DIRS)
        for fn in sorted(fns):
            if len(out) >= MAX_WALK_FILES or time.monotonic() > deadline:
                return out, True
            p = os.path.join(dp, fn)
            try:
                st = os.lstat(p)
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode):
                out.append((p, st))
    return out, False


def grep(a: dict, root: Path, wd: Path, seconds: float) -> str:
    """The Grep tool: regex search below `root`; paths in the result are relative to the task workdir `wd`."""
    mode = a.get("output_mode") or "files_with_matches"
    show_n = bool(a.get("-n", True))
    before, after = int(a.get("-B", 0)), int(a.get("-A", 0))
    if int(a.get("-C", 0)) > 0:
        before = after = int(a["-C"])
    multiline = bool(a.get("multiline"))
    try:
        rx = re.compile(a["pattern"], (re.IGNORECASE if a.get("-i") else 0) | (re.DOTALL if multiline else 0))
    except (re.error, RecursionError, OverflowError) as e:
        raise SearchError(f"Error: invalid regex: {e}") from None
    globs = expand_braces(a["glob"]) if a.get("glob") else []
    tglobs = fs._type_globs(a.get("type") or "")
    base = root if root.is_dir() else root.parent
    deadline = time.monotonic() + seconds
    files, partial = list_files(root, seconds)
    hits, skipped = [], 0
    for p, st in files:
        if time.monotonic() > deadline:
            partial = True
            break
        if st.st_size > MAX_SCAN_BYTES:
            skipped += 1
            continue
        if globs and not any(fs.match_glob(g, os.path.relpath(p, base)) for g in globs):
            continue
        if tglobs and not any(fnmatch.fnmatchcase(os.path.basename(p), g) for g in tglobs):
            continue
        h = fs._scan_file(p, str(wd), rx, mode, show_n, multiline, before, after)
        if h:
            hits.append(h)
    note = (PARTIAL if partial else "") + (f"... [{skipped} file(s) over 8 MiB skipped] ...\n" if skipped else "")
    if not hits:
        return "No matches found" + (("\n" + note) if note else "")
    hits.sort(key=lambda h: h[0])
    lines: list[str] = []
    for rel, n, ls in hits:
        lines += ls if mode == "content" else [f"{rel}: {n}" if mode == "count" else rel]
    return fs._format(lines, int(a.get("head_limit", 250)), int(a.get("offset", 0))) + note


def _limit_cpu(seconds: float) -> None:
    """A second line of defence: the kernel ends this process when it burns more CPU than the walk budget allows."""
    try:
        import resource
        limit = int(seconds) + 10
        _, hard = resource.getrlimit(resource.RLIMIT_CPU)
        resource.setrlimit(resource.RLIMIT_CPU, (limit if hard == resource.RLIM_INFINITY else min(limit, hard), hard))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    except (ImportError, ValueError, OSError):
        pass


def main() -> None:
    req = json.loads(sys.stdin.read())
    seconds = float(req.get("seconds") or 15)
    _limit_cpu(seconds)
    try:
        out: dict = {"ok": True, "text": grep(req["args"], Path(req["root"]), Path(req["wd"]), seconds)}
    except SearchError as e:
        out = {"ok": False, "error": str(e)}
    except OSError as e:
        out = {"ok": False, "error": f"Cannot search: {e.strerror or type(e).__name__}"}
    sys.stdout.write(json.dumps(out))  # ASCII only, so odd file names cannot break the pipe


if __name__ == "__main__":
    main()
