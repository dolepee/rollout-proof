"""Record one ordinary MQTT 3.1.1 publisher without an intent file.

One local Unix socket, one clean client, one closed stream. We submit each
retained write in a fresh clean session on the isolated guest. This is not
a transparent network proxy. The client only receives actual broker replies.
"""
import base64
import contextlib
import os
import socket

from .contract import digest, encoded, need, parse
from .diagnostics import Interrupted
from .engine import publisher_limit
from .guest import field, packet
from .imported import outgoing


def take(sock, count):
    buf = bytearray()
    while len(buf) < count:
        part = sock.recv(count-len(buf))
        need(part, "publisher closed before the required MQTT exchange")
        buf.extend(part)
    return bytes(buf)


def receive(sock):
    first = take(sock, 2)
    header, count = first, first[1]
    if count >= 128:
        more = take(sock, 1)
        need(0 < more[0] < 128, "noncanonical or oversized client frame")
        header += more
        count = count - 128 + 128*more[0]
    need(count <= 612, "unsupported client MQTT frame length")
    return header + take(sock, count)


@contextlib.contextmanager
def client_session(path, launch=None, connect_timeout=None):
    need(hasattr(socket, "AF_UNIX"), "use a Unix host with local socket support")
    need(len(os.fsencode(path)) < 100, "use a shorter relative output directory for the local socket")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
        server.bind(os.fspath(path))
        try:
            server.listen(1)
            if launch is None:
                print("READY for one local publisher:", path, flush=True)
            with (launch(path) if launch else contextlib.nullcontext()) as app:
                role = "trusted-publisher" if app else "manual-publisher"
                wait = publisher_limit(connect_timeout, 20) if app else 120
                server.settimeout(0.5 if app else wait)
                for _ in range(2*wait if app else 1):
                    try:
                        conn, _ = server.accept()
                        break
                    except TimeoutError:
                        if app and app.poll() is not None:
                            raise Interrupted("trusted publisher exited before connecting to the local capture socket",
                                              role, "publisher-launch", "exited-before-connecting") from None
                else:
                    raise Interrupted(f"no publisher connected within {wait} seconds; check its local startup",
                                      role, "publisher-launch", "timeout", wait)
                with conn:
                    conn.settimeout(20)
                    yield conn
        finally:
            path.unlink(missing_ok=True)


def capture(q, app, desired, origin, anchor, archived, launch=None, connect_timeout=None):
    """Verify the serial exchange against the client's frames, live or offline."""
    path = origin / "journal.jsonl"
    rows = [] if q.live else archived.splitlines(keepends=True)
    pos, tail = 0, anchor
    packets, events = [], []
    context = client_session(origin.parent / "publisher.sock", launch, connect_timeout) if q.live else contextlib.nullcontext()
    with context as conn, (path.open("xb") if q.live else contextlib.nullcontext()) as ledger:
        def inbound():
            if q.live:
                return receive(conn)
            need(pos < len(rows), "missing client frame in socket journal")
            data = parse(rows[pos])
            return bytes.fromhex(data["sent"])

        def persist(request, response):
            nonlocal pos, tail
            row = encoded(dict(sent=request.hex(), reply=response.hex(), previous=tail))
            if q.live:
                ledger.write(row+b"\n")
                ledger.flush()
                os.fsync(ledger.fileno())
                if response:
                    conn.sendall(response)
            else:
                need(rows[pos] == row+b"\n", "client stream and actual QNX reply differ")
            tail, pos = digest(row), pos+1

        connect = inbound()
        expected = packet(16, field(b"MQTT")+b"\4\2\0\x3c"+field(app["client_id"].encode()))
        need(connect == expected, "need approved MQTT 3.1.1 client ID, clean session, keepalive 60, no auth/will")
        extra, initial = q.wire(base64.b64encode(connect).decode())
        need(not extra, "unexpected broker handshake")
        persist(connect, base64.b64decode(initial["response"], validate=True))
        for n in range(1, desired["tip"] - app["base"] + 1):
            raw = inbound()
            need(raw != b"\xe0\0", "publisher stopped before the approved final revision")
            mid, (topic, value) = outgoing(raw)
            need(mid == n.to_bytes(2, "big"), "expect consecutive packet IDs from one fresh client")
            need(topic in desired["required"], "publisher topic outside approved scope")
            response, wire = q.wire(base64.b64encode(connect + raw).decode())
            need(response == b"\x40\x02"+mid, "missing actual broker PUBACK")
            persist(raw, response)
            packets.append(wire)
            events.append(dict(seq=app["base"]+n, topic=topic,
                               op="put" if value is not None else "delete", value=value))
        end = inbound()
        need(end == b"\xe0\0", "expected clean MQTT DISCONNECT after the approved final revision")
        if q.live:
            need(not conn.recv(1), "additional data after publisher disconnect")
        persist(end, b"")
        need(q.live or pos == len(rows), "unexpected extra client evidence")
    return events, packets, tail
