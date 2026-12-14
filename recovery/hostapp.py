"""Run only an explicitly reviewed, bounded local Python app in scratch.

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
from typing import NamedTuple

from .contract import digest, exact, need, parse, pin
from .diagnostics import Interrupted
from .engine import save

KIND = "standalone-python-role-state-payload/1"
PROFILE_KIND = "standalone-python-invocation-profile/1"
SPLIT_KIND = "standalone-python-role-invocation-profile/1"
ROLES = ("station", "audit")
PROFILE_SCHEMA = "qnx-host-invocation-profile/1"
OPTION = r"--?[A-Za-z0-9][A-Za-z0-9-]{0,31}"
WORD = r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}"
TIMEOUT = 10
MAX_TIMEOUT = 30
RUNTIME_LIMIT = 64 * 1024 * 1024


def scope(runner, profiled=False):
    exact(runner, "kind entry_sha256 interpreter_sha256" + (" invocation_sha256" if profiled else ""))
    need(runner["kind"] in ((PROFILE_KIND, SPLIT_KIND) if profiled else (KIND,))
         and pin(runner["interpreter_sha256"]) and (not profiled or pin(runner["invocation_sha256"])),
         "unsupported or unpinned local app runner")
    sources = runner["entry_sha256"]
    if runner["kind"] == SPLIT_KIND:
        exact(sources, "station audit")
        need(all(pin(sources[role]) for role in ROLES) and sources["station"] != sources["audit"],
             "pin two distinct trusted local entry points by role")
    else:
        need(pin(sources), "unsupported or unpinned local app runner")


def app_arguments(args):
    shared = getattr(args, "trusted_app", None)
    paths = {role: getattr(args, role + "_app", None) for role in ROLES}
    return shared, paths


def source_paths(args, split):
    shared, paths = app_arguments(args)
    if split:
        need(shared is None and all(paths.values()),
             "supply both explicit role entry points, without a shared entry point")
        return paths
    need(shared is not None and not any(paths.values()),
         "supply the approved shared entry point, without role-specific entry points")
    return {"shared": shared}


def invocation(path, expected):
    from .readback import snapshot
    need(path is not None and pin(expected),
         "supply the locally reviewed invocation profile and its separately approved SHA256")
    raw = snapshot(path, limit=4096)
    need(digest(raw) == expected, "invocation profile differs from its separately approved SHA256")
    return invocation_shape(parse(raw))


def invocation_shape(spec):
    exact(spec, "schema station audit")
    need(spec["schema"] == PROFILE_SCHEMA, "unsupported invocation profile")
    for role in ROLES:
        args = spec[role]
        need(type(args) is list and 2 <= len(args) <= 16, "use 2 to 16 ordered arguments for " + role)
        placeholders = []
        after_terminator = False
        for arg in args:
            if type(arg) is str:
                need(re.fullmatch(WORD, arg) or (not after_terminator and
                     (arg == "--" or re.fullmatch(OPTION, arg))),
                     "static invocation arguments must be simple words, option names or a single --")
                after_terminator = after_terminator or arg == "--"
                continue
            need(type(arg) is dict, "invalid typed invocation argument")
            exact(arg, "input equals" if "equals" in arg else "input")
            kind = arg["input"]
            need(kind in ("state", "payload"), "only state and payload may fill invocation operands")
            if "equals" in arg:
                need(not after_terminator and type(arg["equals"]) is str and
                     re.fullmatch(OPTION, arg["equals"]), "equals requires a fixed option name before --")
            placeholders.append(kind)
        need(len(placeholders) == 2 and set(placeholders) == {"state", "payload"},
             "each role must use exactly one state and one payload operand")
    return spec


def operands(spec, role, scratch_state, payload):
    if spec is None:
        return [role, scratch_state, payload]
    data = {"state": str(scratch_state), "payload": payload}
    return [arg if type(arg) is str else
            ((arg["equals"] + "=") if "equals" in arg else "") + data[arg["input"]]
            for arg in spec[role]]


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


def entry_bytes(path):
    from .readback import snapshot
    need(path is not None and path.suffix == ".py", "supply a trusted standalone .py file")
    return snapshot(path)


def entry(path, expected):
    need(pin(expected), "supply a trusted standalone .py file and its independently approved SHA256")
    raw = entry_bytes(path)
    need(digest(raw) == expected, "local app source differs from its separately approved SHA256")
    return raw


def token(payload):
    # Not a path, URL, command-line flag, or command fragment. The exact
    # recorded token is passed as ONE argument; it is never transformed.
    need(type(payload) is str and re.fullmatch(WORD, payload),
         "unattended replay needs simple positional payload tokens; use manual capture for other values")


def require_streams(streams):
    exact(streams, "station audit")
    for stream in streams.values():
        need(type(stream) is list and 1 <= len(stream) <= 16, "unsupported local app delivery stream")
        for value in stream:
            token(value)


def approve(args, streams):
    shared_pin = getattr(args, "trusted_app_sha256", None)
    pins = {role: getattr(args, role + "_app_sha256", None) for role in ROLES}
    _, roles = app_arguments(args)
    split = any(v is not None for v in (*roles.values(), *pins.values()))
    paths = source_paths(args, split)
    inv = getattr(args, "invocation_profile", None)
    inv_pin = getattr(args, "invocation_profile_sha256", None)
    if split:
        need(shared_pin is None and inv is not None and all(pin(pins[role]) for role in ROLES),
             "separate entry points require both app digests and an invocation profile, without a shared digest")
    else:
        pins = {"shared": shared_pin}
    if inv is not None or inv_pin is not None:
        invocation(inv, inv_pin)
    for name, path in paths.items():
        entry(path, pins[name])
    require_streams(streams)
    return runner_approval(pins, inv_pin)


def runner_approval(pins, inv_pin):
    split = set(pins) == set(ROLES)
    need(split or set(pins) == {"shared"}, "supply trusted local app source hashes")
    _, runtime = interpreter()
    kind = SPLIT_KIND if split else PROFILE_KIND if inv_pin is not None else KIND
    approved = dict(kind=kind, entry_sha256=pins if split else pins["shared"], interpreter_sha256=runtime)
    if inv_pin is not None:
        approved["invocation_sha256"] = inv_pin
    scope(approved, inv_pin is not None)
    return approved


def kill_group(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


class Runner:
    def __init__(self, root, runtime, codes, pins, states, approved, spec, timeout=None):
        self.root, self.runtime, self.codes, self.pins = root, runtime, codes, pins
        self.states, self.approved, self.spec = states, approved, spec
        self.timeout = TIMEOUT if timeout is None else timeout

    def unchanged(self):
        path, pinning = interpreter()
        need(path == self.runtime and pinning == self.approved["interpreter_sha256"],
             "local interpreter differs from the approved run")
        for name, code in self.codes.items():
            entry(code, self.pins[name])

    def apply(self, role, payload):
        need(role in self.states, "invalid local app role")
        token(payload)
        self.unchanged()
        code = self.codes[role] if role in self.codes else self.codes["shared"]
        argv = [self.runtime, "-I", "-B", "-S", "-X", "utf8", code,
                *operands(self.spec, role, self.states[role], payload)]
        env = {"PATH": "", "HOME": str(self.root), "TMPDIR": str(self.root), "LC_ALL": "C"}
        with subprocess.Popen(argv, cwd=self.states[role].parent, env=env,
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              start_new_session=True) as child:
            try:
                code = child.wait(timeout=self.timeout)
            except BaseException as error:
                kill_group(child)
                child.wait()
                if isinstance(error, subprocess.TimeoutExpired):
                    # The original exception includes argv and private scratch paths.
                    message = (
                        "%s local command timed out after %g seconds; no application receipt was sealed. "
                        "Check that the app finishes synchronously before preparing a fresh rehearsal."
                        % (role, self.timeout)
                    )
                    if self.timeout < MAX_TIMEOUT:
                        message += f" If the trusted command is simply slow, use --app-timeout-seconds up to {MAX_TIMEOUT}."
                    raise Interrupted(message, role, "app-invocation", "timeout", self.timeout) from None
                if isinstance(error, KeyboardInterrupt):
                    raise Interrupted("local app capture interrupted; use a fresh rehearsal",
                                      role, "app-invocation", "operator-interrupt") from None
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


class ApprovedInputs(NamedTuple):
    runtime: Path
    mapped: dict | None
    invocation_path: Path | None
    original: dict[str, Path]
    pins: dict[str, str]
    programs: dict[str, bytes]


def preflight(args, task):
    """Bind all trusted execution inputs without opening any application state."""
    pinned = task["runner"]
    split = pinned["kind"] == SPLIT_KIND
    profiled = pinned["kind"] in (PROFILE_KIND, SPLIT_KIND)
    scope(pinned, profiled)
    invocation_path = getattr(args, "invocation_profile", None)
    need((invocation_path is not None) == profiled,
         "supply an invocation profile only for its separately approved profiled run")
    mapped = invocation(invocation_path, pinned["invocation_sha256"]) if profiled else None
    original = source_paths(args, split)
    pins = pinned["entry_sha256"] if split else {"shared": pinned["entry_sha256"]}
    programs = {name: entry(path, pins[name]) for name, path in original.items()}
    require_streams(task["broker"]["streams"])
    runtime, runtime_pin = interpreter()
    need(runtime_pin == pinned["interpreter_sha256"], "local interpreter differs from the approved run")
    return ApprovedInputs(runtime, mapped, invocation_path, original, pins, programs)


@contextmanager
def trial(inputs, task, paths, profile, timeout=None):
    from .readback import snapshot
    pinned = task["runner"]
    runtime, mapped, invocation_path, original, pins, programs = inputs
    split = pinned["kind"] == SPLIT_KIND
    with tempfile.TemporaryDirectory(prefix="rollout-host-app-") as tmp:
        root = Path(tmp).resolve(strict=True)
        codes = {}
        for name, program in programs.items():
            codes[name] = root/("approved-" + name + ".py" if split else "approved.py")
            save(codes[name], program)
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
        runner = Runner(root, runtime, codes, pins, states, pinned, mapped, timeout)
        yield runner
        runner.unchanged()
        if invocation_path is not None:
            invocation(invocation_path, pinned["invocation_sha256"])
        for name, path in original.items():
            entry(path, pins[name])
        for role, path in paths.items():
            actual = snapshot(path, profile[role]["read"]["kind"].startswith("sqlite-"))
            need(digest(actual) == task["policy"][role]["baseline"], "approved starting file changed during replay")
