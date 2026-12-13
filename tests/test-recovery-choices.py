import json
from pathlib import Path
import runpy
import unittest

ROOT = Path(__file__).resolve().parent.parent
api = runpy.run_path(str(ROOT / "verify-recovery-choices.py"))
E = api["E"]
RAW = (E / api["COMPARISON"]).read_text()
META = json.loads(next(x.split("=", 1)[1] for x in (E / api["SUITE"]).read_text().splitlines()
                       if x.startswith("ROLLOUT_PROVENANCE=")))


class ProofTest(unittest.TestCase):
    def test_observed_table(self):
        self.assertEqual(api["comparison"](RAW, META), {
            "in_place_downgrade":(False,0), "restore_v1_backup":(True,1), "roll_forward":(True,2)})

    def test_wrong_hash(self):
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            api["pin"]((RAW + "\n").encode(), api["DIGESTS"][api["COMPARISON"]], "changed")

    def test_wrong_binary(self):
        with self.assertRaisesRegex(ValueError, "broker 1 differs"):
            api["comparison"](RAW, dict(META, broker_sha256=["0"*64, META["broker_sha256"][1]]))

    def test_structural_contradictions(self):
        # Exercise semantics on changed in-memory observations independently of whole-file pins.
        for before, after in [
            ("restore_v1_backup ready=1 retained_before=1 retained_after=0",
             "restore_v1_backup ready=1 retained_before=1 retained_after=1"),
            ("phase=compare_downgrade format=4 device=1036 inode=76",
             "phase=compare_downgrade format=4 device=1036 inode=77"),
            ("restored_format3_snapshot format=3", "restored_format3_snapshot format=4"),
            ("suback=1 bounded_receive_timeout=1","suback=0 bounded_receive_timeout=1"),
            ("compare-roll-forward pid=462869", "compare-roll-forward pid=458773"),
            ("RESTORE_COMPARE_STATUS=0","RESTORE_COMPARE_STATUS=1"),
            ("broker=v2 topic=rollout-proof/after payload=accepted-by-v2-after-upgrade",
             "broker=v2 topic=rollout-proof/after payload=incorrect"),
        ]:
            with self.subTest(change=after):
                self.assertIn(before, RAW)
                with self.assertRaises(ValueError):
                    api["comparison"](RAW.replace(before, after), META)


if __name__ == "__main__":
    unittest.main()
