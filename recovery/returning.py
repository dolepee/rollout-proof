"""Rehearse one durable, offline MQTT 3.1.1 settings subscriber, not a production client."""
import base64
import re

from .contract import exact, need
from .guest import field, packet, unpack

PLANS = ("session-journal", "session-latest", "logical-latest")
PING = b"\xc0\0"
PONG = b"\xd0\0"
RESUMED = b"\x20\x02\x01\0"
NEW = b"\x20\x02\0\0"


def validate(client, plan, policy, publisher_id, seed=None):
    if plan not in PLANS:
        need(client is None, "choose an explicit session plan when using --returning")
        return
    need(client is not None, "supply an independent --returning policy for this plan")
    need(type(client) is dict and client.get("schema") in ("qnx-return/1", "qnx-return/2"),
         "unsupported returning policy")
    explicit = client["schema"] == "qnx-return/2"
    exact(client, "schema gateway release base tip client_id semantics topic first" +
          (" queue_at_backup" if explicit else ""))
    need(client["semantics"] == "replaceable-setting",
         "only replaceable settings; never compact a command, event or sequence")
    need(type(client["base"]) is int and type(client["tip"]) is int and
         all(client[k] == policy[k] for k in ("gateway", "release", "base", "tip")),
         "returning policy does not match this release and revision window")
    cid = client["client_id"]
    need(type(cid) is str and re.fullmatch("[A-Za-z0-9]{1,23}", cid) and cid != publisher_id,
         "use a distinct alphanumeric returning client ID (1..23 characters)")
    need(type(client["topic"]) is str and type(client["first"]) is str and
         policy["required"].get(client["topic"]) == client["first"],
         "require the same present setting on first delivery and in retained state")
    if explicit:
        need(client["queue_at_backup"] in ("empty", "pending-seed"),
             "choose empty or pending-seed for the lab queue at backup")
        if client["queue_at_backup"] == "pending-seed":
            need(seed and client["topic"] in seed and seed[client["topic"]] is not None,
                 "pending-seed requires an existing baseline setting on the subscriber topic")


def strategies(client, events):
    """Preserve every other operation, including deletes, at its original position."""
    indices = [i for i, (name, _) in enumerate(events) if name == client["topic"]]
    need(indices and all(events[i][1] is not None for i in indices),
         "need at least one update and no deletions on the replaceable setting")
    need(len(indices) + (client.get("queue_at_backup") == "pending-seed") <= 16,
         "at most 16 deliveries including the initial queued setting")
    last = [event for i, event in enumerate(events) if i not in indices[:-1]]
    return {"session-journal": events, "session-latest": last, "logical-latest": last}


def connect(client):
    return packet(0x10, field(b"MQTT") + b"\4\0\0\x3c" + field(client["client_id"].encode()))


def exchange(q, data):
    # A PINGRESP is required *as well as* the existing bounded exchange and EOF.
    raw = q.loopback(base64.b64encode(data + PING).decode())
    need(raw.endswith(PONG), "missing final PINGRESP on subscriber check")
    return raw[:-2]


def decode(raw, topic, op):
    names = field(topic.encode())
    frames = {}
    while raw:
        body, raw = unpack(raw, op)
        mid = body[len(names):len(names)+2]
        payload = body[len(names)+2:]
        need(body.startswith(names) and len(mid) == 2 and mid != b"\0\0" and
             mid not in frames and len(frames) < 16, "wrong setting or ambiguous delivery identifier")
        need(0 < len(payload) <= 512 and payload.decode().isprintable(), "invalid delivered setting")
        frames[mid] = body
    return frames


def settle(q, hello, frames, op):
    # The guest bridge does one bounded request per connection. Carry forward
    # the IDs we actually received. Require exactly their DUP copies on resume,
    # then a *separate* clean queue observation. Never count retries as updates.
    if frames:
        acks = b"".join(packet(0x40, mid) for mid in frames)
        retries = b"".join(packet(op | 8, body) for body in frames.values())
        need(exchange(q, hello + acks) == RESUMED + retries, "unexpected QoS 1 acknowledgement replay")
    need(exchange(q, hello) == RESUMED, "session not present or queued settings remain")


def enroll(q, client, baseline):
    topic = client["topic"]
    hello = connect(client)
    sub = packet(0x82, b"\0\1" + field(topic.encode()) + b"\1")
    ack = NEW + packet(0x90, b"\0\1\1")
    reply = exchange(q, hello + sub)
    need(reply.startswith(ack), "expected new session and exact QoS 1 SUBACK")
    frames = decode(reply[len(ack):], topic, 0x33)
    need(values(topic, frames) == ([baseline[topic]] if topic in baseline else []),
         "initial subscriber setting did not match the baseline")
    settle(q, hello, frames, 0x33)


def values(topic, frames):
    return [frame[len(topic.encode())+4:].decode() for frame in frames.values()]


def probe(q, client, baseline, required):
    """Read only a sacrificial restore. Check the seed independently of the queue."""
    marker = sorted(baseline)[0]
    seed = {name: baseline.get(name) for name in required}
    retained = q.observations({"witness": marker, "required": seed})
    need(retained == seed, "restored initial retained state differs from the source baseline")
    hello = connect(client)
    reply = exchange(q, hello)  # No new subscription on this clone either.
    need(reply.startswith(RESUMED), "initial queue probe did not resume the required session")
    frames = decode(reply[4:], client["topic"], 0x32)
    queued = values(client["topic"], frames)
    expected = [baseline[client["topic"]]] if client["queue_at_backup"] == "pending-seed" else []
    need(queued == expected, "backup queue missing or different from the approved condition")
    settle(q, hello, frames, 0x32)
    return queued


def observe(q, client, writes, queued=()):
    hello = connect(client)
    reply = exchange(q, hello)  # Deliberately no SUBSCRIBE on return.
    if reply == NEW:
        return False, []
    need(reply.startswith(RESUMED), "no unambiguous MQTT session response on return")
    frames = decode(reply[4:], client["topic"], 0x32)
    need(frames, "session present but no setting delivered; cannot infer success from silence")
    # A proven backlog is an observation of the checkpoint, NOT a replay operation.
    expected = list(queued) + [value for topic, value in writes if topic == client["topic"]]
    need(len(frames) == len(expected),
         "incomplete or unexpected number of queued deliveries")
    delivered = values(client["topic"], frames)
    # This is a controlled single-writer comparison, not a guess that a broker
    # silently coalesced missing deliveries. Contradictory evidence cannot pass.
    need(delivered == expected, "delivery sequence does not match the controlled replay")
    settle(q, hello, frames, 0x32)
    return True, delivered


def assess(client, resumed, delivered):
    if not resumed:
        return "required session lost; no message delivered"
    if delivered[0] != client["first"]:
        return "wrong first setting"
    if any(value != client["first"] for value in delivered):
        return "unexpected later setting"
    return None
