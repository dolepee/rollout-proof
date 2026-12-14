"""Run only an explicitly reviewed, positional local Python app in scratch.

A trusted app is not sandboxed by this launcher. The operator must use an
isolated lab and only code which works on the supplied state file.
"""
from contextlib import contextmanager
from hashlib import sha256
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import tempfile

from .contract import digest, exact, need, pin
from .engine import save

KIND = "standalone-python-role-state-payload/1"
TIMEOUT = 10
RUNTIME_LIMIT = 64 * 1024 * 1024


def scope(runner):
    exact(runner, "kind entry_sha256 interpreter_sha256")
    need(runner["kind"] == KIND and pin(runner["entry_sha256"]) and pin(runner["interpreter_sha256"]),
         "unsupported or unpinned local app runner")


def interpreter():
    path = Path(sys.executable).resolve(strict=True)
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as f:
        before = os.fstat(f.fileno())
        need(stat.S_ISREG(before.st_mode) and 0 < before.st_size <= RUNTIME_LIMIT,
             "unsupported local Python interpreter file")
        content = sha256()
        count = 0
        while block := f.read(1024 * 1024):
            count += len(block)
            need(count <= RUNTIME_LIMIT, "local Python interpreter exceeded its size bound")
            content.update(block)
        after = os.fstat(f.fileno())
        need(count == before.st_size and before.st_mtime_ns == after.st_mtime_ns
             and before.st_ctime_ns == after.st_ctime_ns and before.st_ino == path.stat(follow_symlinks=False).st_ino,
             "local Python interpreter changed while pinning it")
    return path, content.hexdigest()


def entry(path, expected):
    from .readback import snapshot
    need(path is not None and path.suffix == ".py" and pin(expected),
         "supply a trusted standalone .py file and its independently approved SHA256")
    raw = snapshot(path)
    need(digest(raw) == expected, "local app source differs from its separately approved SHA256")
    return raw


def token(payload):
    # Not a path, URL, command-line flag, or command fragment. The exact
    # recorded token is passed as ONE argument; it is never transformed.
    need(type(payload) is str and re.fullmatch("[A-Za-z0-9][A-Za-z0-9._-]{0,63}", payload),
         "unattended replay needs simple positional payload tokens; use manual capture for other values")


def require_streams(streams):
    exact(streams, "station audit")
    for stream in streams.values():
        need(type(stream) is list and 1 <= len(stream) <= 16, "unsupported local app delivery stream")
        for value in stream:
            token(value)


def approve(path, expected, streams):
    entry(path, expected)
    require_streams(streams)
    _, runtime = interpreter()
    return dict(kind=KIND, entry_sha256=expected, interpreter_sha256=runtime)


def kill_group(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


class Runner:
    def __init__(self, root, runtime, code, states, approved):
        self.root, self.runtime, self.code, self.states, self.approved = root, runtime, code, states, approved

    def unchanged(self):
        path, pinning = interpreter()
        need(path == self.runtime and pinning == self.approved["interpreter_sha256"],
             "local interpreter differs from the approved run")
        entry(self.code, self.approved["entry_sha256"])

    def apply(self, role, payload):
        need(role in self.states, "invalid local app role")
        token(payload)
        self.unchanged()
        argv = [self.runtime, "-I", "-B", "-S", "-X", "utf8", self.code, role, self.states[role], payload]
        env = {"PATH": "", "HOME": str(self.root), "TMPDIR": str(self.root), "LC_ALL": "C"}
        with subprocess.Popen(argv, cwd=self.states[role].parent, env=env,
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              start_new_session=True) as child:
            try:
                code = child.wait(timeout=TIMEOUT)
            except BaseException:
                kill_group(child)
                child.wait()
                raise
            try:
                os.killpg(child.pid, 0)
            except ProcessLookupError:
                pass
            else:
                kill_group(child)
                raise ValueError("trusted app left a background process; only a synchronous CLI is supported")
        need(code == 0, "%s local command failed (exit %d); application receipt unavailable" % (role, code))
        return code


@contextmanager
def trial(args, task, paths, profile):
    from .readback import snapshot
    pinned = task["runner"]
    scope(pinned)
    program = entry(args.trusted_app, pinned["entry_sha256"])
    require_streams(task["broker"]["streams"])
    runtime, runtime_pin = interpreter()
    need(runtime_pin == pinned["interpreter_sha256"], "local interpreter differs from the approved run")
    with tempfile.TemporaryDirectory(prefix="rollout-host-app-") as tmp:
        root = Path(tmp).resolve(strict=True)
        program_copy = root/"approved.py"
        save(program_copy, program)
        states = {}
        for role, path in paths.items():
            spec = profile[role]["read"]
            raw = snapshot(path, spec["kind"].startswith("sqlite-"))
            need(digest(raw) == task["policy"][role]["baseline"], "starting file changed before copying it")
            parent = root/role
            parent.mkdir()
            suffix = {"sqlite-rows": ".sqlite", "sqlite-value": ".sqlite",
                      "json-field": ".json", "text": ".txt"}[spec["kind"]]
            states[role] = parent/("state" + suffix)
            save(states[role], raw)
        runner = Runner(root, runtime, program_copy, states, pinned)
        yield runner
        runner.unchanged()
        entry(args.trusted_app, pinned["entry_sha256"])
        for role, path in paths.items():
            actual = snapshot(path, profile[role]["read"]["kind"].startswith("sqlite-"))
            need(digest(actual) == task["policy"][role]["baseline"], "approved starting file changed during replay")
