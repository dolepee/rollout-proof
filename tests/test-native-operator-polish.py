"""Host C setup diagnostics and mocked publisher lifecycle; no VM or network."""
from contextlib import nullcontext
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from recovery import client, diagnostics, engine, gate
from recovery.contract import digest, encoded


class NativeAdapter(unittest.TestCase):
    def test_adapter_setup_error_does_not_become_a_policy_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            binary = directory/"rollout-proof"
            subprocess.run([os.environ.get("CC", "cc"), "-D_XOPEN_SOURCE=700", "-std=c11",
                            "-Wall", "-Wextra", "-Werror", str(ROOT/"src/rollout.c"),
                            str(ROOT/"src/process.c"), "-o", str(binary)], check=True, timeout=30)
            manifest = directory/"private-path-manifest"
            line = "name host_check\nadapter private-adapter\ncomponent x\ncomponent y\nexpect ok 1\n"
            manifest.write_text(line)
            adapter = directory/"private-adapter"
            def run():
                return subprocess.run([str(binary), "gate", str(manifest), "upgrade", "x", "y"],
                                      capture_output=True, text=True, timeout=10)
            for exists in (False, True):
                with self.subTest(exists=exists):
                    if exists:
                        adapter.write_text("#!/bin/sh\nprintf '0 ok 1\\n1 ok 1\\n2 ok 1\\n'\n")
                        adapter.chmod(0o644)
                    result = run()
                    self.assertEqual((result.returncode, result.stdout), (1, ""))
                    self.assertIn("Adapter unavailable at manifest line 2", result.stderr)
                    self.assertIn("exists and is executable", result.stderr)
                    self.assertNotIn(str(directory), result.stderr)
                    self.assertNotIn(adapter.name, result.stderr)
            manifest.write_text(line.replace("adapter private-adapter", "adapter private-adapter extra"))
            result = run()
            self.assertEqual((result.returncode, result.stdout), (1, ""))
            self.assertIn("invalid workload manifest", result.stderr)
            manifest.write_text(line)
            adapter.chmod(0o755)
            result = run()
            self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
            self.assertTrue(result.stdout)
            self.assertEqual(result.stderr, "")


class PublisherLifecycle(unittest.TestCase):
    def test_malformed_partial_starting_output_uses_original_fixed_deadline(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p = mock.Mock()
            p.stdin, p.stdout = io.BytesIO(), io.BytesIO(b"p")
            p.poll.return_value = None
            with mock.patch.object(engine.subprocess, "Popen", return_value=p), \
                    mock.patch.object(engine.select, "select", side_effect=[([p.stdout], [], []), ([], [], [])]), \
                    self.assertRaises(diagnostics.Interrupted), \
                    diagnostics.capture_interruptions(root, "native-guest", "fixture-rehearsal"):
                engine.application_writes(SimpleNamespace(live=True), root,
                                          {"changes": [{"topic": "x", "value": "y"}]}, "0"*64)
            marker = json.loads((root/diagnostics.MARKER).read_bytes())
            self.assertEqual((marker["role"], marker["stage"], marker["reason"], marker["timeout_seconds"]),
                             ("fixture-publisher", "publisher-launch", "timeout", 8))
            self.assertFalse(marker["qualification_evidence"])
            p.terminate.assert_called_once()
            p.wait.assert_called_once_with(timeout=5)
            self.assertTrue(p.stdin.closed and p.stdout.closed)

    def test_complete_fixture_intents_and_acknowledgements_keep_existing_contract(self):
        changes = [{"topic": "route", "value": "B"}, {"topic": "route", "value": "C"}]
        packet = {"request": "observed request", "response": "observed acknowledgement"}
        previous = "1"*64
        lines = []
        for event in changes:
            previous = digest(encoded({"event": event, "exchange": packet, "previous": previous}))
            lines += [encoded(event)+b"\n", (previous+"\n").encode()]
        p = mock.Mock()
        p.stdin, p.stdout, p.wait.return_value, p.poll.return_value = io.BytesIO(), io.BytesIO(b"".join(lines)), 0, 0
        target = SimpleNamespace(live=True, put=mock.Mock(return_value=packet))
        with mock.patch.object(engine.subprocess, "Popen", return_value=p), \
                mock.patch.object(engine.select, "select", return_value=([p.stdout], [], [])), \
                mock.patch.object(engine, "publisher_message", wraps=engine.publisher_message) as messages:
            result = engine.application_writes(target, Path("."), {"changes": changes}, "1"*64)
        self.assertEqual(result, ([packet, packet], previous))
        self.assertEqual([call.kwargs["stage"] for call in messages.call_args_list],
                         ["publisher-launch", "publisher-ack", "publisher-intent", "publisher-ack"])
        p.wait.assert_called_once_with(timeout=8)
        self.assertEqual(target.put.call_args_list, [mock.call("route", "B"), mock.call("route", "C")])

    def test_setting_changes_only_launch_wait_not_socket_observation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"mock.sock"
            server, connection = mock.MagicMock(), mock.MagicMock()
            process = mock.Mock()
            process.poll.return_value = None
            server.accept.side_effect = [TimeoutError(), TimeoutError()]
            sockets = mock.MagicMock()
            sockets.__enter__.return_value = server
            with mock.patch.object(client.socket, "socket", return_value=sockets), \
                    self.assertRaises(diagnostics.Interrupted) as stop:
                with client.client_session(path, lambda p: nullcontext(process), connect_timeout=1):
                    self.fail("startup timing out is not a connected publisher")
            self.assertEqual((stop.exception.role, stop.exception.stage, stop.exception.limit),
                             ("trusted-publisher", "publisher-launch", 1))
            self.assertEqual(server.accept.call_count, 2)
            server.settimeout.assert_called_once_with(0.5)

            server.reset_mock()
            server.accept.side_effect = None
            server.accept.return_value = (connection, None)
            for launch, timeout, expected in ((None, None, 120), (lambda p: nullcontext(process), None, 0.5)):
                with self.subTest(expected=expected), mock.patch.object(client.socket, "socket", return_value=sockets):
                    server.settimeout.reset_mock()
                    connection.settimeout.reset_mock()
                    with client.client_session(path, launch, connect_timeout=timeout) as ready:
                        self.assertIs(ready, connection)
                    server.settimeout.assert_called_once_with(expected)
                    connection.settimeout.assert_called_once_with(20)

    def test_trusted_exit_uses_bounded_setting_and_redacts_subprocess_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for limit in (None, 3):
                with self.subTest(limit=limit):
                    work = root/str(limit)
                    work.mkdir()
                    child = mock.MagicMock()
                    child.__enter__.return_value = child
                    child.poll.return_value = None
                    child.wait.side_effect = [subprocess.TimeoutExpired(["private-command"], limit or 5,
                                             stderr=b"private stderr"), 0]
                    with mock.patch.object(gate.subprocess, "Popen", return_value=child), \
                            self.assertRaises(diagnostics.Interrupted) as stop, \
                            diagnostics.capture_interruptions(work, "native-guest", "publisher-capture"):
                        with gate.start(b"# reviewed fixture", b"mock wheel", work/"mock.sock", limit):
                            pass
                    marker = (work/diagnostics.MARKER).read_text()
                    data = json.loads(marker)
                    self.assertEqual((data["role"], data["stage"], data["reason"], data["timeout_seconds"]),
                                     ("trusted-publisher", "publisher-exit", "timeout", limit or 5))
                    for protected in ("private-command", "private stderr", str(root)):
                        self.assertNotIn(protected, marker)
                        self.assertNotIn(protected, str(stop.exception))
                    self.assertFalse(data["qualification_evidence"])
                    self.assertEqual(child.wait.call_args_list, [mock.call(timeout=limit or 5), mock.call()])
                    child.kill.assert_called_once()

    def test_timeout_range_is_narrow_and_does_not_treat_boolean_as_seconds(self):
        for value in (0, 31, True, "8"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                engine.publisher_limit(value)
        self.assertEqual((engine.publisher_limit(None, 20), engine.publisher_limit(None, 5),
                          engine.publisher_limit(30)), (20, 5, 30))


if __name__ == "__main__":
    unittest.main()
