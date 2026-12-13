"""No network, QEMU or SDK required. Replay the two real recorded guest sessions."""
import base64
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from recovery import publisher, imported
from recovery.guest import Capture, CHANNEL, field, packet, unpack
from recovery.writer import check_packet
from recovery.contract import encoded, parse
from recovery.engine import identity
from rollback import DESK_SOURCE, EXAMPLES

APP = ROOT / "examples/publisher"
TARGET = ROOT / "examples/import/packing.target.json"
EXPORT = ROOT / "evidence/publisher/desk"
TRIAL = ROOT / "evidence/import/desk"
KIOSK = ROOT / "evidence/publisher/kiosk"
KIOSK_TRIAL = ROOT / "evidence/import/kiosk"
KIOSK_SOURCE = "86cf16419b6cec1e802d3cd22ddb29767f10164a05b423a3dc56ec3b4377f167"
KIOSK_CONTRACT = "e612c5969e66ed4927aa0790d5ec0a95838360199f9cd33eee752e5b28ff16de"
KIOSK_RECEIPT = "54223cc3f8b1124c7eb8747365dfb3d80ecc0e5676fccded0c5418163e196732"


class PublisherTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.data = publisher.source_files(EXPORT)

    def cli(self, code, *args):
        proc = subprocess.run([sys.executable, "-BS", str(ROOT/"rollback.py"), *map(str, args)],
                              cwd=self.tmp, text=True, capture_output=True)
        self.assertEqual(code, proc.returncode, proc.stdout + proc.stderr)
        return proc.stdout + proc.stderr

    def test_preflight_and_source_match(self):
        args = ["--publisher", APP/"desk.publisher.json",
                "--requirements", APP/"desk.requirements.json", "--target", TARGET]
        message = self.cli(0, "preflight", *args)
        digest = identity({k:self.data[k] for k in publisher.INPUTS})
        self.assertIn(digest, message)
        self.assertIn("1..512 printable UTF-8", message)
        self.assertIn("GNU awk", message)
        self.assertIn("No guest specified", message)
        self.assertNotIn("QUALIFIED", message)
        self.assertIn(EXAMPLES["desk"][0], self.cli(0, "verify-source", "--record", EXPORT,
                                                   "--receipt", DESK_SOURCE))

    def test_evidence_linked_without_manual_translation(self):
        generated = publisher.readback(self.data, EXPORT/"source")
        for name, raw in generated.items():
            self.assertEqual((EXPORT/name).read_bytes(), raw)
            if name != "contract.json":
                self.assertEqual((TRIAL/name).read_bytes(), raw)
        rows = list(map(parse, generated["journal.jsonl"].splitlines()))
        self.assertEqual([row["seq"] for row in rows], [217,218,219,220])
        self.assertEqual([row["op"] for row in rows], ["put","put","delete","put"])
        self.assertNotEqual(parse(self.data["request.json"])["nonce"],
                            parse((TRIAL/"request.json").read_bytes())["nonce"])

    def test_accept_and_hold(self):
        ok = json.loads(self.cli(0, "example", "desk", "--json"))
        self.assertEqual(ok["qualified"], "backup-journal")
        self.assertEqual(ok["observations"]["backup-journal"]["met"], 4)
        bad = json.loads(self.cli(2, "example", "desk", "--plan", "backup-positive", "--json"))
        self.assertEqual(bad["observations"]["backup-positive"]["errors"],
                         {"desk/banner":"deleted value returned"})
        self.assertIsNone(bad["qualified"])

    def test_topic_limit_before_guest(self):
        app = parse(self.data["writer.json"])
        app["seed"]["desk/" + "q"*92] = "en"
        p = self.tmp/"input.json"
        p.write_bytes(encoded(app))
        msg = self.cli(3, "preflight", "--publisher", p, "--requirements", APP/"desk.requirements.json",
                       "--target", TARGET, "--guest", self.tmp/"no-guest")
        self.assertIn("desk/qqq", msg)
        self.assertIn("1..96", msg)

    def test_unsupported_bytes(self):
        app = parse(self.data["writer.json"])
        app["changes"][0]["value"] = "x\n"
        with self.assertRaisesRegex(ValueError, "printable UTF-8"):
            publisher.validate(dict(self.data, **{"writer.json":encoded(app)}))

    def test_native_socket_replays_maximum_payload_and_short_frame(self):
        self.assertIn(KIOSK_CONTRACT, self.cli(0, "verify-source", "--record", KIOSK,
                                               "--receipt", KIOSK_SOURCE))
        self.assertEqual(parse((KIOSK/"source/request.json").read_bytes())["channel"], CHANNEL)
        self.assertEqual(parse((KIOSK_TRIAL/"request.json").read_bytes())["channel"], CHANNEL)
        for name in ("baseline.json", "journal.jsonl"):
            self.assertEqual((KIOSK/name).read_bytes(), (KIOSK_TRIAL/name).read_bytes())
        baseline = parse((KIOSK/"baseline.json").read_bytes())["values"]
        self.assertEqual(baseline["site/01"], "test")  # 7+4, previously impossible
        frame = bytes.fromhex(parse((KIOSK/"journal.jsonl").read_bytes().splitlines()[0])["publish_hex"])
        # 96 topic + 2 topic length + 2 packet id + 512 UTF-8 payload = 612.
        self.assertEqual(frame[:5], bytes.fromhex("33e4040060"))
        self.assertEqual(len(frame[103:]), 512)
        self.assertEqual(parse(frame[103:])["title"], "Réception des bagages")
        args = ("verify", "--contract", KIOSK/"contract.json", "--pin", KIOSK_CONTRACT,
                "--record", KIOSK_TRIAL, "--receipt", KIOSK_RECEIPT, "--json")
        self.assertEqual(parse(self.cli(0, *args))["qualified"], "backup-journal")
        hold = parse(self.cli(2, *args, "--plan", "backup-positive"))
        self.assertEqual(hold["observations"]["backup-positive"]["errors"],
                         {"kiosk/banner": "deleted value returned"})
        self.assertIsNone(hold["qualified"])

    def test_socket_missing_ack_or_no_clean_eof_stops(self):
        data = publisher.source_files(KIOSK)
        ack = parse(data["journal.jsonl"].splitlines()[0])["exchange"]["response"].encode()
        self.assertEqual(data["serial.jsonl"].count(ack), 1)
        for source, replacement, reason in ((ack, b"IAIAAA==", "PUBACK"),
                (b"SOCKET_RC=0", b"SOCKET_RC=124", "complete guest TCP exchange")):
            original = data["serial.jsonl"]
            data["serial.jsonl"] = original.replace(source, replacement, 1)
            with self.assertRaisesRegex(ValueError, reason):
                publisher.readback(data, KIOSK/"source")
            data["serial.jsonl"] = original

    def test_ordinary_utf8_bytes_not_characters(self):
        imported.valid_values({"desk/lang":"en", "d"*96:"é"*256})
        for value in ("é"*257, "", "x\0y", "x\ty", "a"*513):
            with self.assertRaisesRegex(ValueError, "printable UTF-8"):
                imported.valid_values({"desk/lang":value})

    def test_bounded_variable_length_and_writer_agree(self):
        client = bytes.fromhex("101600044d5154540402000a000a") + b"0102030405"
        for size in (1, 27, 28, 155, 512):
            topic, mid = "a"*96, b"\0\12"
            payload = ("é"*(size//2) + "x"*(size%2)).encode()
            body = field(topic.encode()) + mid + payload
            publish = packet(0x33, body)
            if size == 155:
                self.assertEqual(publish[:3], b"\x33\xff\x01")
            self.assertEqual(unpack(publish, 0x33), (body,b""))
            ack = b"\x40\x02"+mid
            intent = dict(op="put",topic=topic,value=payload.decode())
            check_packet(intent, dict(request=base64.b64encode(client+publish), packet_id=10,
                                      response=base64.b64encode(b"\x20\2\0\0"+ack)))
            _, result = imported.decode(dict(op="put",publish_hex=publish.hex(),puback_hex=ack.hex()))
            self.assertEqual(result,(topic,payload.decode()))

    def test_malformed_length_or_incomplete_packet(self):
        for bad in (b"\x31\x80", b"\x31\x80\0", b"\x31\x80\x81", b"\x31\x80\x01A",
                    b"\x30\x01x", b"\x31\xe5\x04"+b"x"*613):
            with self.assertRaises(ValueError):
                unpack(bad, 0x31)

    def test_unsupported_channel_or_implicit_legacy_live_run(self):
        q = Capture([])
        q.channel({"nonce":"n","channel":CHANNEL}, "nonce")
        self.assertTrue(q.socket)
        with self.assertRaisesRegex(ValueError, "loopback channel"):
            q.channel({"nonce":"n","channel":"other"}, "nonce")
        with self.assertRaisesRegex(ValueError, "loopback channel"):
            Capture([], object()).channel({"nonce":"n"}, "nonce")

    def test_missing_last_write_against_independent_watermark(self):
        app = parse(self.data["writer.json"])
        app["changes"].pop()
        with self.assertRaisesRegex(ValueError, "watermark"):
            publisher.validate(dict(self.data, **{"writer.json":encoded(app)}))

    def test_missing_explicit_delete(self):
        app = parse(self.data["writer.json"])
        app["changes"][2].update(op="put", value="old")
        with self.assertRaisesRegex(ValueError, "deletion"):
            publisher.validate(dict(self.data, **{"writer.json":encoded(app)}))

    def test_missing_actual_puback_stops_during_raw_readback(self):
        # Read the actual captured wire request. Remove only its acknowledgement
        # from a copy of the source evidence. Keep all original publisher intentions.
        ledger = parse(self.data["journal.jsonl"].splitlines()[2])
        self.assertEqual(ledger["event"]["op"], "delete")
        ack = ledger["exchange"]["response"].encode()
        raw = self.data["serial.jsonl"]
        self.assertEqual(raw.count(ack), 1)
        modified = raw.replace(ack, base64.b64encode(b"\x20\x02\0\0"))
        self.data["serial.jsonl"] = modified
        with self.assertRaisesRegex(ValueError, "PUBACK"):
            publisher.readback(self.data, EXPORT/"source")

    def test_reordered_durable_ledger(self):
        rows = self.data["journal.jsonl"].splitlines(keepends=True)
        rows[0], rows[1] = rows[1], rows[0]
        self.data["journal.jsonl"] = b"".join(rows)
        with self.assertRaisesRegex(ValueError, "out-of-order"):
            publisher.readback(self.data, EXPORT/"source")

    def test_wrong_source_binary_in_captured_commands(self):
        actual = parse(self.data["writer.json"])["source"]["broker_sha256"].encode()
        raw = self.data["serial.jsonl"]
        self.assertIn(actual, raw)
        self.data["serial.jsonl"] = raw.replace(actual, b"0"*64)
        with self.assertRaisesRegex(ValueError, "source broker"):
            publisher.readback(self.data, EXPORT/"source")

    def test_incomplete_export_does_not_start_rehearsal(self):
        missing = self.tmp/"missing.jsonl"
        stream = (EXPORT/"journal.jsonl").read_bytes().splitlines(keepends=True)
        del stream[2]
        missing.write_bytes(b"".join(stream))
        out = self.tmp/"not-created"
        msg = self.cli(3, "rehearse", "--contract", EXPORT/"contract.json", "--pin", EXAMPLES["desk"][0],
                       "--baseline", EXPORT/"baseline.json", "--journal", missing, "--guest",
                       self.tmp/"no-guest", "--out", out)
        self.assertIn("journal differs", msg)
        self.assertFalse(out.exists())

    def test_export_compared_to_source(self):
        altered = self.tmp/"changed"
        shutil.copytree(EXPORT, altered)
        (altered/"baseline.json").write_bytes(b"{}")
        msg = self.cli(3, "verify-source", "--record", altered, "--receipt", DESK_SOURCE)
        self.assertIn("differs from recorded source", msg)

    def test_changed_input_not_approved(self):
        self.data["writer.json"] += b"\n"
        with self.assertRaisesRegex(ValueError, "changed after preflight"):
            publisher.readback(self.data, EXPORT/"source")


if __name__ == "__main__":
    unittest.main()
