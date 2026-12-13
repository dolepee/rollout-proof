# Check the three Mosquitto recovery choices

Run this from the source checkout:

```sh
python3 verify-recovery-choices.py
```

No network, QNX SDK, QEMU or third-party Python packages are required. This reads observations from two previous QNX test guests. It does **not** boot QNX, rerun a broker, or treat a recorded result as a prediction about another release.

| Operator action | Was the broker ready? | Messages recovered |
| --- | --- | --- |
| Downgrade 1.5.6 to 1.5.5 in place | No | 0 of 2 |
| Restore the pre-upgrade backup and run 1.5.5 | Yes | 1 of 2 |
| Restart 1.5.6 on the existing checkpoint | Yes | 2 of 2 |

The old backup was made before the second publish. The comparison subscriber on that topic received a subscription acknowledgement but no retained payload during the one-second window. “0 of 2” for the in-place downgrade means the broker did not start; it does **not** mean both messages were erased. Restarting the newer broker proved they were still present.

## Evidence and provenance

* **Suite and its paired recovery capture:** [suite](../evidence/qnx-8.0.0-clean-checkout.txt), [recovery](../evidence/qnx-8.0.0-mqtt-recovery.txt) and [compiled recovery-adapter checksum](../evidence/qnx-8.0.0-mqtt-recovery.adapter.sha256). These files are pinned exactly as shipped in the [046ba62 source](https://github.com/dolepee/rollout-proof/tree/046ba62280435204897541121c04d7fc00226837). The suite identifies the earlier native source commit `1d21f403c345d2685f3175c2a8f55a128d0a7734`. The existing verifier checks the manifests, checks the same native checker and broker identities across those captures, recomputes the gates, and checks the actual recovered payloads.
* **Separate backup comparison:** [mosquitto-backup-comparison.txt](../evidence/mosquitto-backup-comparison.txt) is the exact `recorded-comparison.txt` member of the [codelab ZIP](https://github.com/dolepee/rollout-proof/releases/download/qnx-046ba62/rollout-proof-046ba62-codelab.zip) on the [public release](https://github.com/dolepee/rollout-proof/releases/tag/qnx-046ba62). The ZIP contains the `046ba62` source bundle plus the comparison probe. Its transcript does not claim to be another run of the primary checker. The verifier matches both broker SHA-256s across the independent guests and checks snapshot identities, payloads, the original old-broker refusal, the subscription timeout, and the three branch summaries. It does **not** assume the two guests generated identical database files.
* Original ZIP SHA-256: `80b23990da923f526407a6a3d574506fc03aff235637cf96030d6cfcdd0e6f32`. Comparison member SHA-256: `d14535e0be328b6d40168c5ec1f7747d5fa249aa97441aa8104d333a7b09a274`. You can independently compare the archived member: `python3 verify-recovery-choices.py --codelab-zip /path/to/rollout-proof-046ba62-codelab.zip`.
* `verify-report.py --html ...` renders the **base** report; it does not include the comparison captured in the codelab. The published [combined release report](https://github.com/dolepee/rollout-proof/releases/download/qnx-046ba62/rollout-proof-046ba62-release-decisions.html) includes both. The new command verifies the decisions and input bytes, not the presentation HTML.
* To get new evidence rather than check saved evidence, follow the [codelab](https://github.com/dolepee/rollout-proof/releases/tag/qnx-046ba62) on a licensed QNX SDK build host. The gate regression command is `python3 -B tests/test-recovery-choices.py`.
