# Manifest and receipt compatibility

Match the **interface**, not just the schema suffix. A text adapter manifest
and a JSON approval describe different tests. There is no automatic historical
receipt converter, arbitrary backup format converter, or compatibility promise
for unknown schema versions. Preserve original files, pins and evidence
together. To change the test, use new trusted inputs and get a new approval.

| Existing input | What the current verifier accepts | How to change scope safely |
| --- | --- | --- |
| Text adapter manifest | [Unversioned text directives](using-rollout-proof.md), including `component` and `expect`; `schema` is not a valid directive. | Copy and edit the manifest and trusted adapter. Recheck baseline and every step, including a wrong-order or measured-failure control. Re-run, do not claim the earlier order was requalified. |
| `qnx-shared/1` | [Original same-topic proof](shared-topic.md) against the independently pinned publisher source and declared client policies. | To use your own compatible stopped checkpoint, prepare a new request with `shared-plan` and approved checkpoint, pin and facts. Do not relabel the old request. |
| `qnx-shared/2` | [Owned stopped-checkpoint proof](stopped-checkpoint.md) with an approved backup and facts; this classic mode requires an empty audit queue at the checkpoint. | To preserve a known pending audit queue, supply separately approved ordered prefix evidence and its independently retained pin to a **new** `shared-plan` request. |
| `qnx-shared/3` | [Owned checkpoint with known audit backlog](stopped-checkpoint.md#preserve-a-known-pending-audit-queue). Prefix plus new acknowledged history must match the complete ordered observations, with repeated application values preserved. | Unknown or uncorroborated initial history is out of scope. Record the approved prefix independently on a sacrificial clone; do not assume an empty queue or label observed output an approval. |
| Paired app receipts | `qnx-shared-app/1` (manual), `qnx-shared-app-local/1` (local fixed arguments), and `qnx-shared-app-local/2` (approved invocation profile), via [check-shared-app](shared-app.md). | For new local jobs, use the optional guided `qnx-host-rehearsal-job/1` input with `rehearse-shared-app --prepare`, then review and approve. This job is not a receipt. A changed app, runtime, argument profile, baseline, expectation or broker binding requires a new run. Previously sealed receipts remain on their original verification path. |
| Host checkpoint preflight | The exact [eKuiper file/latest-route profile](host-preflight.md), with `rollout-host-checkpoint-approval/1` and `rollout-host-checkpoint-observation/1`. | Keep this separate from a broker or native proof. It rechecks an explicitly pinned, closed host observation; it does not convert checkpoint files or qualify an unlisted eKuiper build. |

The relevant acceptance paths are [the text parser](../src/rollout.c),
[shared broker requests](../recovery/shared.py),
[paired app requests](../recovery/shared_app.py) and
[the guided job parser](../recovery/guided.py).

## Check compatibility without converting a receipt

From a complete checkout, run the three commands separately in Bash or Zsh.
They reproduce the original same-topic HOLD, the owned empty-checkpoint pass,
and a STOP when a different broker run is mixed into the approved old proof.
They use Python only, launch no apps and do not rewrite evidence.

~~~sh
original=(check-shared --record evidence/shared/source
  --receipt f3446effd9042b115ce095fac617ca87d100514e467d884f5ed7c7ea49929436
  --plan session-latest --trial evidence/shared/trial
  --result 09ac90246c415f88d156cb1b28fc7675ef8f58ee550fb9cbce855f0ea366ff12)
old_run=af4738d1454fb4e8b4cd57315fd6be843ec358f4e418beb673f977c3744d1afb
owned_run=2d88284bdceb029b2facafac723ba173a871c128e503cbecd9708f6f8dcd7f16

python3 rollback.py "${original[@]}" --run "$old_run"   # 2: HOLD

python3 rollback.py check-shared --record evidence/checkpoint/source \
  --receipt adde015248d1a3da1ba600a54393afef8afab4acbaa5b044f5866b93eeb1ce0f \
  --plan session-journal --trial evidence/checkpoint/empty --run "$owned_run" \
  --result d428d32814f05cbd3c86995e102cb07d19dd9533e83f338011ead1066ed63ecf  # 0

python3 rollback.py "${original[@]}" --run "$owned_run" # 3: STOP, wrong approval
~~~

The separately downloadable `qnx-shared/3` example has an **exact historical
checkout requirement**, described in its
[public evidence release](https://github.com/dolepee/rollout-proof/releases/tag/pending-audit-evidence-v1).
Use the checkout pinned by that packet for its verifier; its version
restriction is not a claim that the current broker CLI dropped v3 support.
A successful replay applies only to the named approved release, plan, scope,
and observed outcome. It does not attest who approved it, that it is still
the current choice, or that real equipment is safe to deploy.
