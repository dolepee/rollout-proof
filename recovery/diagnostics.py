"""Write only bounded diagnostic metadata; these files are never evidence."""
from contextlib import contextmanager, suppress
import json
import os
import subprocess

MARKER = "capture-interrupted.json"


class Interrupted(ValueError):
    def __init__(self, message, role, stage, reason, limit=None):
        super().__init__(message)
        self.role, self.stage, self.reason, self.limit = role, stage, reason, limit


def mark(root, error):
    data = dict(schema="qnx-capture-interruption/1", qualification_evidence=False,
                role=error.role, stage=error.stage, reason=error.reason,
                next_step="Keep this output unchanged; use a fresh approved capture after checking the lab.")
    if error.limit is not None:
        data["timeout_seconds"] = error.limit
    # This is a new file in an already reserved private capture output. Never
    # overwrite anything or disclose paths, arguments, pins or raw tool output.
    fd = os.open(root/MARKER, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write((json.dumps(data, sort_keys=True) + "\n").encode("ascii"))
        stream.flush()
        os.fsync(stream.fileno())


@contextmanager
def capture_interruptions(root, role, stage):
    try:
        yield
    except (Interrupted, KeyboardInterrupt, subprocess.TimeoutExpired) as exc:
        if isinstance(exc, Interrupted):
            error = exc
        elif isinstance(exc, KeyboardInterrupt):
            error = Interrupted("capture interrupted by operator; use a fresh approved capture",
                                role, stage, "operator-interrupt")
        else:
            error = Interrupted("a bounded capture process timed out; check the lab and use fresh outputs",
                                role, stage, "timeout")
        # The primary STOP still matters if diagnostics cannot be written.
        with suppress(OSError):
            mark(root, error)
        raise error from None
