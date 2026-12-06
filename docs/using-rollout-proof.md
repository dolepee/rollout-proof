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
replacement. Each `metric` must be one declared with `expect`. Example:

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
- a missing metric is a failure, not a pass,
- the **first** expectation that does not match names the failing metric and
  blocks that order,
- values are parsed as integers; anything else is rejected.

An adapter is a normal program — shell, C, Python — provided it follows the
argument and stdout contract. `src/mqtt.c` is a working implementation of the
same contract inside the checker.

## 3. Run it

```sh
# What orders exist under the declared constraints?
rollout-proof plan workloads/mqtt.conf

# One explicit order you have decided to ship.
rollout-proof verify workloads/mqtt.conf upgrade broker subscriber

# Search a direction, or verify the order you name.
rollout-proof gate workloads/mqtt.conf upgrade broker subscriber
rollout-proof gate workloads/mqtt.conf rollback
```

Exit codes:

| Code | Meaning |
| --- | --- |
| `0` | Verified: every tested order met every expectation. |
| `2` | Blocked: an order failed; the first failed metric is named. |
| `3` | Inconclusive: the declared order was not established, or eligible orders were left untested within budget. |
| `1` | Usage or manifest error. |

Output is one JSON object per line with `workload`, `direction`, `verdict`,
`coverage`, `unexecuted`, and on failure the `step`, `component` and
`first_failed_metric`. `unexecuted` counts policy-eligible orders the budget did
not reach — read it before treating an approval as more than "the order you
declared passed its own trial".

## 4. What a decision means

- **Verified** is scoped to what ran. Read `coverage` and `unexecuted` with it.
- **Blocked** names the requirement that failed — the failure you did not want
  to find on a gateway.
- **Inconclusive** is a correct answer, not an error: the tool will not claim
  what it did not test.

A gate decision measures the orders you chose to test, with the untested count
printed beside it. It is not a proof that every order is safe.

## 5. Licence

Building and running the guest needs a licensed QNX SDP 8.0 with the QNX SQLite
Database package on an x86-64 Linux host. Reading the recorded evidence does
not — the verifier is plain Python:

```sh
python3 verify-report.py evidence/qnx-8.0.0-clean-checkout.txt --require-mqtt \
    --require-provenance --mqtt-recovery evidence/qnx-8.0.0-mqtt-recovery.txt \
    --html rollout-report.html
```
