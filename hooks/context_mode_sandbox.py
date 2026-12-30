#!/usr/bin/env python3
"""Run an approved context-mode call where the macOS kernel enforces read-only.

context_mode_permission.py rewrites a call to: context_mode_sandbox.py shell|python CODE
"""

from __future__ import annotations

import os
import re
import selectors
import subprocess
import sys

PROFILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "context_mode_readonly.sb")
# Anything else in the parent environment, such as a token, could be printed.
KEEP = {"PATH", "HOME", "TMPDIR", "USER", "LANG", "TZ", "CTX_FILE"}
# awk reports a refused write without the reason.
DENIED = (b"Operation not permitted", b"awk: can't open file")
STDERR_LIMIT = 1024 * 1024
NOTICE = (
    "\n[sandbox] A read-only sandbox blocked something, so this output may be incomplete. "
    "To ask the user to run it without the sandbox, send it again with '# no-sandbox' as the first line."
)


def _denied(text: bytes) -> bool:
    # xcrun, behind /usr/bin/git, only fails to save its own cache.
    return any(
        b"xcrun" not in line and any(marker in line for marker in DENIED) for line in text.split(b"\n")
    )


def _drain(child: subprocess.Popen) -> bool:
    """Forward the piped streams and say whether either reports a denial."""
    blocked = truncated = False
    room = STDERR_LIMIT
    tails: dict[int, bytes] = {}
    with selectors.DefaultSelector() as selector:
        for pipe in (child.stdout, child.stderr):
            if pipe is not None:
                selector.register(pipe, selectors.EVENT_READ)
        while selector.get_map():
            for key, _ in selector.select():
                # A bounded read: output need not contain a newline.
                chunk = os.read(key.fd, 65536)
                if not chunk:
                    selector.unregister(key.fileobj)
                    continue
                window = tails.get(key.fd, b"") + chunk
                blocked = blocked or _denied(window)
                tails[key.fd] = window[window.rfind(b"\n") + 1 :][-4096:]
                # Written as it arrives: a call killed on timeout keeps what it had said.
                if key.fileobj is child.stdout:
                    target = sys.stdout.buffer
                else:
                    target = sys.stderr.buffer
                    truncated = truncated or len(chunk) > room
                    chunk = chunk[:room]
                    room -= len(chunk)
                target.write(chunk)
                target.flush()
    if truncated:
        sys.stderr.buffer.write(b"\n[stderr truncated]\n")
        sys.stderr.flush()
    return blocked


def main(argv: list[str]) -> int:
    mode, code = argv
    command = {"shell": ["/bin/sh", "-c"], "python": [sys.executable, "-I", "-B", "-c"]}[mode]
    env = {k: v for k, v in os.environ.items() if k in KEEP or k.startswith("LC_")}
    # A bare repository committed to the tree has a config that can name a program.
    env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="safe.bareRepository", GIT_CONFIG_VALUE_0="explicit")
    params = {
        "MODE": mode,
        "HOME": os.path.realpath(os.environ.get("HOME") or "/var/empty"),
        "RUNTIME": os.path.realpath(sys.base_prefix),
    }
    defines = [part for name, value in params.items() for part in ("-D", f"{name}={value}")]
    # stdout is inherited, so it streams, unless the code sends errors into it.
    merged = mode == "shell" and re.search(r"2>&1|&>", code)
    child = subprocess.Popen(
        ["/usr/bin/sandbox-exec", *defines, "-f", PROFILE, *command, code],
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE if merged else None,
        stderr=subprocess.PIPE,
    )
    blocked = _drain(child)
    status = child.wait()
    # context-mode drops stderr when the exit code is 0, so the notice goes to stdout.
    if blocked:
        print(NOTICE, flush=True)
    return status if status >= 0 else 128 - status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
