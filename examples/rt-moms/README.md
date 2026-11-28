# Rehearse an RT-MOMS cutover on QNX 8

This internal dry run uses unmodified upstream telemetry client and server binaries built from two published RT-MOMS revisions. It exercises the application's functional behavior on QNX 8.0.0 in x86-64 QEMU. The admission pause and one-request queue are part of the rehearsal harness.

| Protocol | RT-MOMS revision |
| --- | --- |
| v2 | [`ca00eb69`](https://github.com/Sanjay5421/qnx-rtos-sorting-filter/commit/ca00eb69a67c64e909011ae3353ec948fbd4f3d1) |
| v3 | [`3e733eeb`](https://github.com/Sanjay5421/qnx-rtos-sorting-filter/commit/3e733eeb2839e77d48746a246f3138ff769c4417) |

## Build the QNX guest

Use a licensed QNX SDP 8.0 on an x86-64 Linux build host, and a QEMU host with Perl and Python 3. Obtain authorization to use the pinned upstream sources and the original v3 Pi image containing the test recordings. Place your authorized copy of the image at `build/rt-moms-inputs/upstream-v3-pi.ifs`. You can stage the sources on a separate networked host and transfer them and the image to the build host.

```sh
mkdir -p build/rt-moms-inputs
git clone --filter=blob:none --no-checkout \
    https://github.com/Sanjay5421/qnx-rtos-sorting-filter.git build/rt-moms-inputs/upstream
bash examples/rt-moms/prepare-sources.sh build/rt-moms-inputs/upstream build/rt-moms-inputs/sources
```

Use the exact checker from a [QNX suite run](../../README.md#build-and-run-in-qemu). Use its capture when verifying the new run.

```sh
. "$HOME/qnx800/qnxsdp-env.sh"
bash examples/rt-moms/build-image.sh build/rt-moms-inputs/sources \
    build/rt-moms-inputs/upstream-v3-pi.ifs build/target/bin/rollout-proof
```

The build checks the published Pi image checksum, extracts the two recording layouts, and builds both pinned RT-MOMS revisions with their upstream application Makefiles. The example guest runs with network devices disabled. For separate QEMU and build hosts, copy `ifs.bin`, `disk-qemu`, and `disk-qemu.vmdk` from `build/qemu-rt-moms/output` to the QEMU host.

## Compare the documented checks with the upgrade gates

```sh
bash run-image.sh build/qemu-rt-moms/output --rt-moms build/qemu/output/evidence.log
python3 verify-report.py build/qemu/output/evidence.log --require-provenance \
    --rt-moms build/qemu-rt-moms/output/evidence.log --html rollout-report.html
```

The runner verifies the evidence before retaining it. The guest runs the seven documented module suites and the service on all four recording channels for each matched revision. It also runs the v3 startup-wait check and 20-run soak. These checks give the dry run its matched-version baseline. [v2 final run instructions](https://github.com/Sanjay5421/qnx-rtos-sorting-filter/blob/ca00eb69a67c64e909011ae3353ec948fbd4f3d1/FINAL-RUN.md) · [v3 checks](https://github.com/Sanjay5421/qnx-rtos-sorting-filter/blob/3e733eeb2839e77d48746a246f3138ff769c4417/docs/TESTING.md)

| Upgrade order | First mixed pair | Observed result |
| --- | --- | --- |
| Server first | v3 server, v2 client | The v2 client rejects the shared-memory header and writes no output. |
| Client first | v2 server, v3 client | The v3 client rejects the shared-memory header and writes no output. |

RT-MOMS uses its protocol version as the shared-memory header version. A client checks the header against its own version when opening the server's region. Both mixed-version requests exited 1. Both reached a healthy matched v3 pair after the second replacement, but the live upgrade gate still returned exit 2 because the intermediate request failed.

## Rehearse the coordinated cutover

1. Pause new submissions. Let the admitted v2 request finish, and place the next request in the test harness queue.
2. Switch to the matched v3 client and server while the queue stays paused.
3. Resume submissions and complete the queued request on v3.

The coordinated gate returned exit 0. The old request and the queued request each completed four blocks and 60,000 samples. Their three binary output files and medians CSV matched the [upstream voltage outputs](https://github.com/Sanjay5421/qnx-rtos-sorting-filter/tree/ca00eb69a67c64e909011ae3353ec948fbd4f3d1/tools/voltage) byte for byte. The verifier checks the guest's checker and harness file hashes, both native mismatch errors, the queue receipts, and the output fingerprints.

The native capture is saved as `build/qemu-rt-moms/output/evidence.log`. Pass that path to `--rt-moms` to add the run to a local report. To run the verifier's RT-MOMS regressions with this capture, use:

```sh
ROLLOUT_RT_MOMS_CAPTURE="$PWD/build/qemu-rt-moms/output/evidence.log" python3 tests/test-evidence.py
```
