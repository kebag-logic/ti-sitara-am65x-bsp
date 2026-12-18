# Developer guide

Tracing, diagnostics and offline tests for the bridge image.

| Page | Read it to |
|---|---|
| [The DIAG switch](diag-switch.md) | turn qualification diagnostics on and off safely |
| [Trace kernel](trace-kernel.md) | build a developer kernel with the kernel tracers, never a release |
| [Tools and logs](tools.md) | read every trace, status block and log in the image |
| [Classic issues](classic-issues.md) | reproduce link flaps, grandmaster changes, rapid reopens |
| [Offline tests](offline-tests.md) | run the host suites and add a regression test |
| [Continuous integration](ci.md) | see what runs on each pull request, and keep private words out of it |
| [Rebuilding a release](../build/reproducible-build.md) | trace a board's files back to the tagged commit |

Design and history:

| Page | Read it to |
|---|---|
| [Traffic priority](../traffic-priority.md) | see why each arbitration point is strict |
| [Ethernet link policy](../link-policy.md) | see why the bridge uses no PAUSE frames and no EEE |
| [USB control bridge](../control-relay.md) | trace AVDECC control between the USB host and Ethernet |
| [Documentation checks](../testing/documentation.md) | run the link, style and placeholder checks on your doc change |
| [Historical TDM8 validation log](../testing/tdm8-validation.md), [manual steps](../testing/manual-steps.md) | read earlier bench procedures and measurements |
| [Original overview](../reference/overview.md), [USB Ethernet gadget](../reference/ethernetgadget.md) | look up the original repository's notes |

Each fixed defect has a page under [findings](../findings/README.md).

## References

| Source |
|---|
| [Runtime diagnostics](../runtime-diagnostics.md) |
| [USB discontinuity diagnostics](../media-diagnostics.md) |
| [Integrator guide](../integrator/README.md) |
| [Manager guide](../manager/README.md) |
| [milan-linux README](../../milan-linux/README.md) |
| [Validation kit README](../../validation/pb2-tsn/README.md) |
