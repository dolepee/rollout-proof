"""Separate synthetic publisher. It does not receive the desired topic values or verdicts.

The parent transports bytes via the QNX guest's fixed loopback client. This process
owns the ordered input stream, validates the actual MQTT request and PUBACK and
persists each acknowledgement before proposing the next write.
"""
import base64
import hashlib
import json
import os
import sys
from pathlib import Path


def canonical(data):
    return json.dumps(data, separators=(",", ":"), sort_keys=True).encode("ascii")


def check_packet(intent, exchange):
    packet = base64.b64decode(exchange["request"], validate=True)
    reply = base64.b64decode(exchange["response"], validate=True)
    # Fixed short CONNECT header with a ten-character clean-session client ID.
    if len(packet) < 30 or packet[:14] != b'\x10\x16\0\4MQTT\4\2\0\n\0\n':
        raise ValueError("missing clean CONNECT")
    message = packet[24:]
    topic = intent["topic"].encode("ascii")
    data = b"" if intent["op"] == "delete" else intent["value"].encode("utf-8")
    packet_id = exchange["packet_id"].to_bytes(2, "big")
    body = len(topic).to_bytes(2, "big") + topic + packet_id + data
    high, low = divmod(len(body), 128)
    length = bytes((low,)) if not high else bytes((128 + low, high))
    if message != b"\x33" + length + body:
        raise ValueError("unexpected retained publish")
    if reply != b'\x20\x02\0\0\x40\x02' + packet_id:
        raise ValueError("missing or mismatched PUBACK")


def main():
    source, target = map(Path, sys.argv[1:3])
    anchor = sys.argv[3]
    intents = json.loads(source.read_bytes())["changes"]
    previous = anchor
    with target.open("xb") as ledger:
        for change in intents:
            print(canonical(change).decode(), flush=True)
            raw = sys.stdin.buffer.readline(2048)
            if not raw:
                raise ValueError("publisher lost its transport")
            exchange = json.loads(raw)
            check_packet(change, exchange)
            row = {"event": change, "exchange": exchange, "previous": previous}
            data = canonical(row)
            ledger.write(data + b"\n")
            ledger.flush()
            os.fsync(ledger.fileno())
            previous = hashlib.sha256(data).hexdigest()
            print(previous, flush=True)


if __name__ == "__main__":
    main()
