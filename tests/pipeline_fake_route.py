"""Synthetic fake route for the C-13 seam tests. Replies are chosen by markers in the
prompt read from stdin; every invocation records its argv. Synthetic fixtures only."""

import json
import os
import sys
import time

VALID = '{"answer": "ok", "prompt_chars": %d}'
INVALID = '{"answer": "bad", "prompt_chars": 0}'
SEMANTIC = '{"answer": "ok", "prompt_chars": 0}'
QUOTA = "usage limit reached. plan resets at 03:00"
ACCEPT = '{"decision": "accept-fixed", "fixed_output": {"answer": "ok", "prompt_chars": 42}}'
RE_PROMPT = '{"decision": "re-prompt", "change": "@RETRY_OK@ try the synthetic job again"}'
UNRESOLVED = '{"decision": "UNRESOLVED", "reason": "synthetic dead end"}'


def record_argv(argv):
    path = os.environ.get("FAKE_ROUTE_RECORD")
    if not path:
        return
    line = json.dumps({"argv": argv, "t": time.time()}) + "\n"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    os.write(fd, line.encode())
    os.close(fd)


def bump_concurrency(sleep_s=0.0):
    path = os.environ.get("FAKE_CONCURRENCY_FILE")
    if not path:
        if sleep_s:
            time.sleep(sleep_s)
        return
    import fcntl

    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    fcntl.flock(fd, fcntl.LOCK_EX)
    state = json.loads(os.pread(fd, 4096, 0) or b'{"cur": 0, "max": 0}')
    state["cur"] += 1
    state["max"] = max(state["max"], state["cur"])
    os.ftruncate(fd, 0)
    os.pwrite(fd, json.dumps(state).encode(), 0)
    fcntl.flock(fd, fcntl.LOCK_UN)
    if sleep_s:
        time.sleep(sleep_s)
    fcntl.flock(fd, fcntl.LOCK_EX)
    state = json.loads(os.pread(fd, 4096, 0))
    state["cur"] -= 1
    os.ftruncate(fd, 0)
    os.pwrite(fd, json.dumps(state).encode(), 0)
    fcntl.flock(fd, fcntl.LOCK_UN)
    os.close(fd)


def call_number():
    path = os.environ.get("FAKE_CALLS_FILE")
    if not path:
        return 1
    import fcntl

    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    fcntl.flock(fd, fcntl.LOCK_EX)
    n = int(os.pread(fd, 64, 0) or b"0") + 1
    os.ftruncate(fd, 0)
    os.pwrite(fd, str(n).encode(), 0)
    fcntl.flock(fd, fcntl.LOCK_UN)
    os.close(fd)
    return n


def main():
    record_argv(sys.argv)
    prompt = sys.stdin.read() if sys.stdin and not sys.stdin.isatty() else ""
    if "--opus" in sys.argv:
        if "@OPUS_ACCEPT@" in prompt:
            print(ACCEPT)
        elif "@OPUS_REPROMPT@" in prompt:
            print(RE_PROMPT)
        else:
            print(UNRESOLVED)
        return
    bump_concurrency(float(os.environ.get("FAKE_SLEEP_S", "0")))
    calls = call_number()
    quota_max = int(os.environ.get("FAKE_QUOTA_MAX", "0"))
    if "@QUOTA@" in prompt and calls <= quota_max:
        print(QUOTA)
    elif "@RETRY_OK@" in prompt:
        print(VALID % len(prompt))
    elif "@INVALID@" in prompt:
        print(INVALID)
    elif "@SEMANTIC@" in prompt:
        print(SEMANTIC)
    else:
        print(VALID % len(prompt))


if __name__ == "__main__":
    main()
