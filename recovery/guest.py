"""One fixed test image, no guest network card and no applications attached.

Live capture and playback share an exact command/echo check. A replay consumes
plain serial text records; it never executes commands from a recording.
"""
import base64
import contextlib
import os
import re
import secrets
import select
import shutil
import subprocess
import time

from .contract import BINARIES, NEW, OLD, digest, exact, need, read
from .diagnostics import Interrupted

BOUND = 2
CHANNEL = "qnx-gawk-tcp/1"
# Stock QNX GNU awk's two-way TCP socket. Preserve the real record terminator
# RT, including LF bytes inside MQTT packets. Only this fixed program runs.
# Wait for the observation window, issue MQTT DISCONNECT, then read through
# the peer's EOF. A broken stream, failed sleep or outer timeout is a STOP.
BRIDGE = b"""BEGIN {
    s="/inet/tcp/0/127.0.0.1/23233"
    while ((r=getline)>0) printf "%s%s",$0,RT |& s
    if (r<0 || fflush(s)!=0 || system("sleep 2")!=0) exit 1
    printf "%c%c",224,0 |& s
    if (fflush(s)!=0) exit 1
    while ((r=(s |& getline))>0) printf "%s%s",$0,RT
    exit r!=0
}
"""
PROMPT = r"; printf '\nRP%s:%d\n' "


class Capture:
    def __init__(self, serial, vm=None):
        self.records, self.vm, self.offset = serial, vm, 0
        self.live = vm is not None
        self.target = None
        self.publisher_slot = None
        self.socket = False

    def channel(self, request, fields):
        # Pre-channel archives keep their exact original command path. A new
        # imported run must never silently downgrade to the old transport.
        self.socket = "channel" in request
        exact(request, fields + (" channel" if self.socket else ""))
        need((self.socket and request["channel"] == CHANNEL) or (not self.socket and not self.live),
             "missing or unsupported QNX loopback channel")

    def receive(self, pattern, limit, stage="guest-command"):
        if not self.live:
            need(self.offset < len(self.records), "incomplete QNX serial evidence")
            item = self.records[self.offset]
            need(isinstance(item, str) and len(item) <= 32768, "invalid QNX record")
        else:
            deadline = time.monotonic() + limit
            raw = bytearray()
            reason = "timeout"
            while len(raw) <= 32768:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                if not select.select([self.vm.stdout], [], [], min(0.25, remaining))[0]:
                    continue
                block = os.read(self.vm.stdout.fileno(), 16384)
                if not block:
                    reason = "serial-ended"
                    break
                raw.extend(block)
                if re.search(pattern, raw):
                    break
            if not re.search(pattern, raw):
                phase = "readiness marker" if stage == "guest-readiness" else "serial command"
                if len(raw) > 32768:
                    reason = "serial-limit"
                summary = {"timeout": f"did not complete within {limit} seconds",
                           "serial-ended": "was not observed before the serial stream ended",
                           "serial-limit": "exceeded the bounded serial output"}[reason]
                raise Interrupted(f"QNX {phase} {summary}; check the isolated guest and use a fresh capture",
                                  "native-guest", stage, reason, limit if reason == "timeout" else None)
            item = raw.decode("ascii")
            self.records.append(item)
        self.offset += 1
        return item.replace("\r", "")

    def boot(self):
        if self.target is not None:
            # A fixed line supplied by the operator, never a shell command.
            marker = self.target["ready"]
            raw = self.receive(rb'(?:^|\n)' + re.escape(marker.encode()) + rb'\r*\n', 75, "guest-readiness")
            need(raw.splitlines().count(marker) == 1, "missing dedicated guest readiness marker")
            return
        raw = self.receive(rb'RESTORE_COMPARE_STATUS=0\r*\n', 75, "guest-readiness")
        need(raw.count("RESTORE_COMPARE_STATUS=") == 1 and "RESTORE_COMPARE_STATUS=0\n" in raw,
             "comparison guest did not complete")
        need(raw.count("RESTORE_COMPARE_TARGET=QNX 8.0.0 x86pc\n") == 1, "unexpected target")
        for i, version in enumerate((OLD, NEW), 1):
            label = "RESTORE_COMPARE_BINARY_mosquitto-v%d=" % i
            need(raw.count(label) == 1 and label + BINARIES[version] + "\n" in raw,
                 "wrong QNX broker fingerprint")

    def command(self, command):
        if self.live:
            token = secrets.token_hex(4)
            line = command + PROMPT + token + " $?\n"
            self.vm.stdin.write(line.encode("ascii"))
            self.vm.stdin.flush()
            pattern = rb"\nRP" + token.encode() + rb":\d+\r*\n"
        else:
            pattern = None
        msg = self.receive(pattern, 20)
        match = re.fullmatch(r"(?:\n|# )*" + re.escape(command + PROMPT) +
                             r"([a-f0-9]{8}) \$\?\n(.*?)\nRP\1:0\n(?:# )?", msg, re.S)
        need(match and (not self.live or match[1] == token),
             "missing or failed QNX command at record %d" % self.offset)
        return match[2].strip()

    def setup(self, binding):
        self.boot()
        need(self.command("uname -srm") == "QNX 8.0.0 x86pc", "QNX identity changed")
        self.command("ifconfig lo0 inet 127.0.0.1 up")
        self.command("mkdir /data/rp && cd /data/rp && bin=/system/rollout-proof/bin")
        if self.target is not None:
            line = self.command("$bin/verify-sha dgst -sha256 $bin/mosquitto-v1")
            need(line and line.split()[-1] == self.target["broker_sha256"],
                 "guest destination binary does not match the approved profile")
        need(self.command("echo CONTRACT=" + binding) == "CONTRACT=" + binding,
             "precommitted contract or run binding changed")
        # Match the supplied, disposable image. This is NOT a production broker configuration.
        self.command(r"printf 'listener 23233 127.0.0.1\nallow_anonymous true\nuser root\n"
                     r"autosave_interval 0\npersistence true\npersistence_location /data/rp/\n"
                     r"persistence_file state.db\n' >conf")
        self.pids, self.counter, self.withdrawn = set(), 0, False
        self.binding = binding
        if self.socket:
            self.upload("io.awk", base64.b64encode(BRIDGE).decode("ascii"))

    def upload(self, name, encoded):
        # Bound every line for the stock developer console. All chunks are
        # complete base64 groups. Neither raw text nor payload is shell syntax.
        need(name in ("io.awk", "outbound"), "unexpected scratch file")
        for n in range(0, len(encoded), 240):
            self.command("echo " + encoded[n:n+240] + "|base64 -d " +
                         (">" if n == 0 else ">>") + name)

    def checkpoint(self, name):
        need(name in ("state.db", "v1.bak", "v2.saved", "arm.db"), "unknown checkpoint")
        output = self.command('$bin/verify-sha dgst -sha256 ' + name)
        fingerprint = output.split()[-1] if output else ""
        need(re.fullmatch("[a-f0-9]{64}", fingerprint), "missing checkpoint digest")
        return fingerprint

    @contextlib.contextmanager
    def broker(self, version):
        need(version == OLD or (version == NEW and not self.withdrawn), "disallowed broker")
        if self.target is not None:
            need(version == OLD or self.publisher_slot is not None,
                 "imports must never start the source broker")
        profile = self.target if version == OLD else self.publisher_slot
        expected = version if profile is None else profile["version"]
        n = 1 if version == OLD else 2
        actual = self.command('cmd=$bin/mosquitto-v%d; $cmd -h | head -1' % n)
        # 2.1.4 may print its own termination line on stderr when -h exits.
        # Keep the version exact on both lines; never accept a substring.
        banner = "mosquitto version " + expected
        if expected == "2.1.4":
            actual = re.sub(r"(?m)^\d{1,12}: " + re.escape(banner) + r" terminating$", "", actual,
                            count=1).strip()
        need(actual == banner, "incorrect broker version banner for slot %d" % n)
        started = self.command('$cmd -c /data/rp/conf > /data/rp/log 2>&1 & pid=$!; '
                               'sleep 1; kill -0 $pid && echo running=$pid || (tail -4 log; false)')
        pid = re.search(r"(?:^|\n)running=(\d+)$", started)
        need(pid and pid[1] not in self.pids, "broker did not start with a fresh process ID")
        self.pids.add(pid[1])
        try:
            yield int(pid[1])
        except BaseException:
            # After the first missing packet, there is no later recorded
            # command we can trust. Keep the original failure diagnostic.
            # The live guest context tears down the isolated VM on error.
            if self.live:
                with contextlib.suppress(Exception):
                    self.command('kill -TERM $pid && wait $pid')
            raise
        else:
            self.command('kill -TERM $pid && wait $pid')

    def exchange(self, body, op):
        # Live publisher/import runs use a raw socket. Earlier recordings and
        # the legacy synthetic fixture still have their own curl commands.
        self.counter += 1
        client = digest((self.binding + ":" + str(self.counter)).encode())[:10].encode()
        connect = packet(16, field(b"MQTT") + bytes([4, 2, 0, 10]) + field(client))
        request = base64.b64encode(connect + packet(op, body)).decode()
        return self.wire(request)

    def loopback(self, request):
        if self.socket:
            self.upload("outbound", request)
            output = self.command("LC_ALL=C timeout 6 awk -f io.awk <outbound >reply; "
                                  "rc=$?; echo SOCKET_RC=$rc; base64 -w 0 reply")
            match = re.fullmatch(r"SOCKET_RC=0\n([A-Za-z0-9+/=]+)", output)
            need(match, "no complete guest TCP exchange; need GNU awk sockets, timeout and broker EOF")
        else:
            need(b"\xff" not in base64.b64decode(request), "unsupported transport byte")
            output = self.command('echo ' + request + '|base64 -d|curl -q -s -N -m ' + str(BOUND) +
                                  ' telnet://127.0.0.1:23233 >reply; rc=$?; echo REPLY_RC=$rc; base64 -w 0 reply')
            match = re.fullmatch(r"REPLY_RC=28\n([A-Za-z0-9+/=]+)", output)
        need(match, "incomplete MQTT loopback exchange")
        return base64.b64decode(match[1], validate=True)

    def wire(self, request):
        data = self.loopback(request)
        need(data[:4] == b"\x20\x02\0\0", "missing MQTT CONNACK")
        return data[4:], {"request": request, "response": base64.b64encode(data).decode()}

    def next_packet_id(self):
        # A TELNET transport collapses CR NUL in a reply. Never choose
        # an ID ending in 0x0d immediately before the granted QoS 0 byte.
        return self.counter + 1 + int(self.counter >= 12)

    def put(self, topic, value):
        ident = self.next_packet_id()
        need(0 < ident < 240, "fixture exceeds supported exchange count")
        packet_id = ident.to_bytes(2, "big")
        payload = b"" if value is None else value.encode("utf-8")
        reply, recorded = self.exchange(field(topic.encode()) + packet_id + payload, 0x33)
        need(reply == b"\x40\x02" + packet_id, "no matching PUBACK")
        return dict(recorded, packet_id=ident)

    def observations(self, contract):
        # Each non-control observation requires a retained positive witness in
        # that same MQTT session. A bare timeout cannot satisfy a deletion.
        witness = contract["witness"]
        observed = {}
        for topic in [witness] + sorted(set(contract["required"]) - {witness}):
            names = [topic] if topic == witness else [topic, witness]
            ident = self.next_packet_id().to_bytes(2, "big")
            payload = b"".join(field(name.encode()) + b"\0" for name in names)
            reply, _ = self.exchange(ident + payload, 0x82)
            ack = packet(0x90, ident + bytes(len(names)))
            need(reply.startswith(ack), "no granted SUBACK for exact topic set")
            reply = reply[len(ack):]
            values = {}
            while reply:
                item, reply = unpack(reply, 0x31)
                length = int.from_bytes(item[:2], "big")
                need(0 < length <= 96 and 2 + length < len(item), "invalid retained topic or value")
                name = item[2:2 + length].decode("ascii")
                val = item[2 + length:].decode("utf-8")
                need(val.isprintable() and len(item)-2-length <= 512, "unsupported retained payload")
                need(name in names and name not in values and val, "wrong topic or duplicate delivery")
                values[name] = val
            need(witness in values and values[witness] == observed.get(witness, values[witness]),
                 "missing or inconsistent same-session retained liveness control")
            observed[topic] = values.get(topic)
        return observed


def field(data):
    return len(data).to_bytes(2, "big") + data


def packet(op, data):
    n = len(data)
    need(n <= 612, "unsupported MQTT frame size")
    header = (op, n) if n < 128 else (op, 128 | (n % 128), n // 128)
    return bytes(header) + data


def unpack(data, op):
    """One bounded frame with canonical MQTT 3.1.1 Remaining Length."""
    need(len(data) >= 2 and data[0] == op, "wrong MQTT packet type or flags")
    n, start = data[1], 2
    if n >= 128:
        need(len(data) >= 3 and 0 < data[2] < 128, "bad MQTT Remaining Length")
        n, start = n - 128 + 128 * data[2], 3
    need(n <= 612 and len(data) >= start + n, "oversized or incomplete MQTT frame")
    return data[start:start + n], data[start + n:]


def check_host(directory):
    """Check host dependencies and the private image layout without a boot."""
    qemu = shutil.which("qemu-system-x86_64")
    need(qemu is not None, "install qemu-system-x86_64 to capture; verify does not require QEMU")
    for name in ("ifs.bin", "disk-qemu"):
        path = directory / name
        need(path.is_file() and not path.is_symlink(), "guest is missing " + name)
    desc = read(directory / "disk-qemu.vmdk").decode()
    spec = [s.strip() for s in desc.splitlines() if s.strip() and not s.startswith("#")]
    need(any(re.fullmatch(r'RW \d+ FLAT "disk-qemu" 0', s) for s in spec)
         and sum("FLAT" in s for s in spec) == 1 and not any("parentFileName" in s for s in spec),
         "use the dedicated flat codelab image")
    return qemu


@contextlib.contextmanager
def boot_guest(directory):
    qemu = check_host(directory)
    # Use the regular image contents as a raw, read-only backing file for a
    # private overlay. Never load arbitrary extents or an external backing chain.
    args = [qemu, "-display", "none", "-monitor", "none", "-serial", "stdio", "-nic", "none",
            "-m", "1G", "-smp", "1", "-cpu", "max", "-icount", "shift=0,sleep=off",
            "-no-reboot", "-snapshot", "-drive", "file=disk-qemu,format=raw,if=ide",
            "-kernel", "ifs.bin"]
    vm = subprocess.Popen(args, cwd=directory, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, bufsize=0)
    try:
        yield Capture([], vm)
    finally:
        vm.terminate()
        try:
            vm.wait(timeout=5)
        except subprocess.TimeoutExpired:
            vm.kill()
            vm.wait()
            raise
        finally:
            vm.stdin.close()
            vm.stdout.close()
