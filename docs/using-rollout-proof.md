# Use Rollout Proof on your own release

This is the part the codelab does not cover: how to point the checker at
**your** components instead of Mosquitto, the watchdog example, or the
eight-component pipeline.

You supply two files:

1. **A workload manifest** — which components exist, what order constraints
   apply, and which measurements the workload must produce.
2. **An adapter program** — the thing that actually replaces components in the
   order the checker asks for, runs the workload, and prints the measurements.

Nothing else is required. The checker plans orders, runs your adapter, compares
the observations against the manifest, and returns a decision.

## 1. The manifest

One directive per line, `#` for comments. The four required directives:

```
name mqtt
adapter ../bin/rollout-mqtt
component broker
component subscriber
expect broker_ready 1
expect subscriber_connected 1
expect retained_match 1
```

| Directive | Meaning |
| --- | --- |
| `name <workload>` | Label used in the decision output. |
| `adapter <path>` | Program the checker runs. Absolute, or relative to the manifest's own directory. |
| `component <name>` | A component replaced during the rehearsal. **At least two.** |
| `expect <metric> <integer>` | A measurement that must hold at **every** step. **At least one.** |

Names use letters, digits, `-` and `_`, up to 39 characters. A manifest supports
at most **8 components**, **32 expectations**, and a **2000**-trial budget cap.

Optional directives:

| Directive | Meaning |
| --- | --- |
| `budget <n>` | Native trials the search may spend (default 200). |
| `prune deterministic-prefixes` | Skip orders sharing an already-failing prefix. |
| `before <upgrade\|rollback> <a> <b>` | `a` must be replaced before `b`. |
| `commute <upgrade\|rollback> <a> <b>` | Order between the two does not matter. |

`workloads/pipeline.conf` is the full example: eight components, the writer
policy expressed as `before` constraints, and `commute` groups for read-only
tools. Start from the closest existing manifest and change names and
expectations.

## 2. The adapter

The checker invokes your adapter as:

```
<adapter> <upgrade|rollback> <component> <component> ...
```

Components arrive in the order to test. The adapter must:

- apply the named direction to those components in that order,
- run the workload's own check after each replacement,
- print one observation per line to stdout: `<step> <metric> <integer>`,
- exit non-zero if the sequence could not be run at all.

`step` is the position in the order, `0` being the baseline before any
replacement. Only metrics declared with `expect` affect the verdict.
Additional well-formed metrics may be emitted and are ignored for the
decision; they still count toward the 32-metric limit per step. Example:

```
0 broker_ready 1
0 subscriber_connected 1
0 retained_match 1
1 broker_ready 1
1 subscriber_connected 1
1 retained_match 1
```

What the checker enforces:

- every expected metric must be emitted at every step, exactly once,
- a missing required metric makes the trial inconclusive, not a pass,
- an observed expectation mismatch after the baseline blocks that order;
  a failing baseline makes the trial inconclusive,
- values are parsed as nonnegative decimal integers; malformed or duplicate
  observations are not accepted.

An adapter is a normal program — shell, C, Python — provided it follows the
argument and stdout contract. `src/mqtt.c` is a working implementation of the
same contract inside the checker.

## 3. Run it

```sh
# CI or a release check: enforce policy for the exact proposed order.
rollout-proof gate workloads/mqtt.conf upgrade broker subscriber

# Diagnose one explicit order without using it as a policy gate.
rollout-proof verify workloads/mqtt.conf upgrade subscriber broker

# Search for a passing plan in one direction, or search both directions.
rollout-proof gate workloads/mqtt.conf rollback
rollout-proof plan workloads/mqtt.conf
```

For an explicit order, list every manifest component exactly once.
Use `gate MANIFEST upgrade|rollback COMPONENT...` for the CI decision.
If the declared precedence rules exclude that order, `gate` returns
`2` with reason `policy_excluded` without running the adapter.
`verify` is a diagnostic: it can run that same excluded order and record
`"policy":"excluded"`, even when its measured checks pass.

| Code | Meaning |
| --- | --- |
| `0` | A tested order met the requirements. For an approving gate or search result, use only the reported `plan`. A successful diagnostic is not policy approval. |
| `2` | The requested order or direction was blocked. This can be a policy refusal rather than a failed workload measurement. |
| `3` | Inconclusive: for example, measurements were incomplete, the search budget was exhausted, or its model could not establish the decision. |
| `1` | Invalid usage, manifest, or setup. |

Output is JSON Lines with different records for steps, trials and decisions.
Step records report the component and first failed metric when applicable.
Search coverage and decision fields such as `scope`, `coverage` and
`unexecuted` are conditional, not present in every decision. When reported,
`unexecuted` counts eligible orders that did not run, not just orders skipped
because of the trial budget.

## 4. What a decision means

A successful search identifies one tested plan. It does not qualify every
eligible order or imply that every other tested order passed. Use a complete
explicit `gate` order to recheck the order you intend to ship. Keep the
recorded plan and observed evidence with the tested inputs and configuration.

## 5. Licence

Building and running the guest needs a licensed QNX SDP 8.0 with the QNX SQLite
Database package on an x86-64 Linux host. Reading the recorded evidence does
not — the verifier is plain Python:

```sh
python3 verify-report.py evidence/qnx-8.0.0-clean-checkout.txt --require-mqtt \
    --require-provenance --mqtt-recovery evidence/qnx-8.0.0-mqtt-recovery.txt \
    --html rollout-report.html
```
