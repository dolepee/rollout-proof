# First hour with Rollout Proof

Start with a recorded decision. Then try a small release-order contract that
you can copy and change. Both exercises run on an isolated macOS or Linux host
without a QNX SDK, VM, broker, network after acquisition, or paid account.
Neither exercise authorizes a deployment.

**Looking for the CatalogLab demo case?** [Verify the recorded dual-queue rehearsal](https://github.com/dolepee/rollout-proof/releases/tag/dual-queue-evidence-v1) with the release guide and its pinned checkout `aba4efc`. It is separate from the bundled exercise below and requires no QNX SDK to recheck.

## 1. Check a recorded release, about five minutes

Use a complete source checkout or source archive, including `evidence/`.
Use Python 3.10 or newer. Start from the source root:

~~~sh
python3 -BS tools/rollout-proof-setup.py doctor
~~~

If your prerequisites pass, run the three controls separately. Two nonzero
exits are expected; do not chain these commands with `&&`.

~~~sh
python3 -BS tools/rollout-proof-setup.py start --case pass  # exit 0
python3 -BS tools/rollout-proof-setup.py start --case hold  # exit 2
python3 -BS tools/rollout-proof-setup.py start --case stop  # exit 3
~~~

| Control | Result | What made the difference |
| --- | --- | --- |
| `pass` | Exit 0, qualified in rehearsal | The complete acknowledged journal restores all four requirements in the recorded guest. |
| `hold` | Exit 2, measured HOLD | The requested positive-only journal puts a retired setting back. A better alternative does not change this plan's result. |
| `stop` | Exit 3, STOP | This control deliberately supplies an invalid saved gate receipt for a different bundled rehearsal. No plan qualifies on that input. |

Add `--json` after `start` to receive the underlying verifier's JSON unchanged.
These commands recheck prior captures; they do not boot QNX. Your checkout
identity is not the source identity of a historical guest run.

Use `python3 -BS tools/rollout-proof-setup.py --version` to see the local
source identity. `version` reports the exact local Git commit and Git's worktree status when
available. For an archive without Git metadata or a machine without Git, it
reports the commit as **unknown**. Its `host-tools/1` SHA256 covers the path
and bytes of the launcher, the root host verifier/report files and
`recovery/*.py`. It is not the hash of an archive, the entire checkout,
capture, signature, native build or test image. Save your original download or
release digest separately when you need that identity. Git's clean status does
not enumerate ignored files. Use `version --json` for structured output.

### Optional: Install the local host command

This adds a **`rollout-proof-host`** command to a directory you choose. It is
not a published package and does not install the separate native
`rollout-proof` binary. It downloads nothing, needs no administrator access,
and does not change your PATH or shell configuration. To try it in a
disposable prefix, run from the source root:

~~~sh
prefix=$(mktemp -d)
python3 -BS tools/rollout-proof-setup.py install --prefix "$prefix"

PATH="$prefix/bin" rollout-proof-host doctor
PATH="$prefix/bin" rollout-proof-host start --case pass
~~~

The PATH assignments apply only to those invocations. Once installed you can
run the command from any working directory. For a persistent install, use an
existing private directory you own instead of the temporary prefix. You can
also call `"$prefix/bin/rollout-proof-host"` directly. Installation creates
only `bin/rollout-proof-host` and, if necessary, `bin/` under the prefix.
It refuses symlinked install directories, group- or world-writable
directories, and replacing an existing command.

The launcher points to this source directory and the Python executable path
used to install it. It does not copy or freeze their contents. Keep both
locations available; if either moves, remove this launcher and install it
again from the new source or Python. Its `version` describes the actual
source it uses, not a fabricated package version. With PATH restricted as
above, Git is not available, so `version` reports the checkout commit as
unknown and still prints the scoped host-tools fingerprint. The replayed
guest build continues to have its own separately recorded identity.

To remove just the command, run `rm -i -- "$prefix/bin/rollout-proof-host"`
after confirming this is the prefix you selected. Removing it does not change
the source, Python installation, PATH, or evidence.

## 2. Try an order contract you can change, about fifteen minutes

You need a POSIX shell, a C11 compiler on `PATH` (`cc` below) and the same
Python available as `python3`. These commands build only the **portable host
checker**, not any QNX program or image. They run a file-only adapter that
creates its own temporary synthetic state. Inspect the two files before use.

~~~sh
lab=$(mktemp -d)
cp examples/first-hour/warehouse.conf examples/first-hour/adapter.py "$lab/"
chmod u+x "$lab/adapter.py"
cc -D_XOPEN_SOURCE=700 -std=c11 -Wall -Wextra -Werror \
  src/rollout.c src/process.c -o "$lab/rollout-proof"

"$lab/rollout-proof" gate "$lab/warehouse.conf" upgrade store writer  # 0
"$lab/rollout-proof" gate "$lab/warehouse.conf" upgrade writer store  # 2
"$lab/rollout-proof" gate "$lab/warehouse.conf" rollback writer store # 0
"$lab/rollout-proof" gate "$lab/warehouse.conf" rollback store writer # 2
~~~

Both paths end at the same versions. Only one order in each direction keeps
the label readable at **every** step. At fault step 1 the checker identifies
`label_visible`. This model assumes writer v1 can use either storage version,
but writer v2 cannot use storage v1; it does not claim any real application
has that compatibility rule. The walkthrough explicitly requests each order
and does not authorize untested orders. Remove the named scratch directory
when you've finished with the copied files.

**Make it yours.** In another scratch copy, change the component names to
two staged artifacts you own. Have your reviewed adapter replace just those
lab copies in the supplied order and perform a separate read-only check of
closed test state after each replace. Set the expected readback in the
manifest before running; don't generate it from what your release produces.
Keep each metric numeric and emit it once per step, including step zero.
Use nonzero adapter exit if a trial cannot be carried out; don't report such
a failure as a successful measurement. Run one known good and one known bad
control before trusting your own results. Use the
[actual adapter contract](using-rollout-proof.md) for allowed directives and
the checker's verdicts (0 verified, 2 blocked, 3 inconclusive, 1 usage).
Do not use an untrusted adapter or a manifest that points to one: the checker
executes that program as you, not in a sandbox.

## 3. Adapt a real broker receipt to your own host app, about twenty minutes

This connects the **existing recorded QNX deliveries** to a small fresh local
app rehearsal. Use macOS or Linux with Python 3.10+ including its SQLite module.
The [job template](../examples/first-hour/release-job.json) describes what to
read from each file, which values should already be present, what station value
is required, and how to pass each delivered token to the
[reviewed stand-in app](../examples/first-hour/release-app.py). No stock app
installation, SDK or live broker is required.

Copy and review both files before running them. In Bash or Zsh:

~~~sh
app_lab=$(mktemp -d)
cp examples/first-hour/release-app.py examples/first-hour/release-job.json "$app_lab/"
python3 "$app_lab/release-app.py" seed "$app_lab/seed"

job=(python3 rollback.py rehearse-shared-app
  --record evidence/checkpoint/source
  --receipt adde015248d1a3da1ba600a54393afef8afab4acbaa5b044f5866b93eeb1ce0f
  --trial evidence/checkpoint/empty --plan session-journal
  --run 2d88284bdceb029b2facafac723ba173a871c128e503cbecd9708f6f8dcd7f16
  --result d428d32814f05cbd3c86995e102cb07d19dd9533e83f338011ead1066ed63ecf
  --job "$app_lab/release-job.json" --trusted-app "$app_lab/release-app.py"
  --station-state "$app_lab/seed/board.json" --audit-state "$app_lab/seed/ledger.sqlite"
  --session "$app_lab/session")
"${job[@]}" --prepare
~~~

Preparation does not run the app. Check the code, arguments, passed broker
receipt, starting readbacks, required station value and three audit entries.
Only after approving, save the printed pin separately:

~~~sh
printf 'Paste the reviewed app run SHA256: '
IFS= read -r app_run
"${job[@]}" --approve-app-run "${app_run:?Use the reviewed app run SHA256}"
~~~

Expected: exit 0. The station saves **pocket**; the audit ledger retains
**opening, pocket, pocket, pocket**. The original seed files stay unchanged.
Use the printed offline verifier command with the original broker record and
trial paths to give a second reviewer a check that needs neither app nor seed.

**Try the meaningful failure.** Use a fresh `app_lab`, repeat the same setup
and add `--legacy-dedupe` to the seed command. Prepare and approve a new pin.
The original broker still passed, the station still saves pocket and the old
audit command exits successfully, but the ledger saves just **opening,
pocket**. Expect HOLD (2), not approval. Leave the old session intact.

For an app you own, choose one closed file per role, map its documented local
CLI options using the two typed placeholders, and set expected values
independently of the rehearsal. Substitute a recording from your approved
lab only when you have the separately saved evidence pins and a compatible
delivery and reader. This workflow trusts the explicit local app; it is not
a sandbox, a production launcher, or evidence of an app running on QNX.

## Pick the next interface for your product

* **Actual native broker recovery:** use [the owned publisher lab](observed-publisher.md)
  or [a compatible stopped backup](stopped-checkpoint.md#bring-your-own-isolated-lab-checkpoint).
  A fresh capture needs an authorized compatible QNX 8 x86pc lab image and
  QEMU, approved source/target fingerprints and a closed journal. Building
  that image requires the licensed SDK/target packages; no images or binaries
  are included here. The host template cannot replace a native capture.
* **Already have a qualified broker recording?** For a closed file or SQLite
  ledger and a trusted standalone host Python CLI, use the
  [single-job manifest](shared-app.md#rehearse-a-supported-app-with-one-job-file).
  Prepare, independently review, then explicitly approve a scratch run.
  [Read-only exchange](shared-app.md) is the supported manual route when the
  app is outside that bounded local runner. Neither runs your app on QNX.
* **Review existing evidence or change a manifest format:** follow
  [Compatibility and migration](manifest-migration.md). Stay with the original
  independently retained pins rather than editing a finished run.

Developers can run the same offline regression command used by the host
workflow. This path additionally needs Git 2.28+, Bash, a C compiler and
Python's SQLite module. The guest-argument tests use stubs, not real guests.

~~~sh
python3 -BS tools/rollout-proof-setup.py doctor --developer
python3 -BS scripts/run-host-tests.py
~~~
