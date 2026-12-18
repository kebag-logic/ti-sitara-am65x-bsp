# Related projects

This BSP builds on four public projects. This page links them; it copies nothing.

## The projects

| Project | What the BSP takes | Pinned in |
|---|---|---|
| [milan-fpga](https://github.com/kebag-logic/milan-fpga) | the control firmware that `milan-ctrld` runs on Linux | [`milan-fpga.pin`](../milan-linux/milan-fpga.pin) |
| [tsn-c-stack](https://github.com/kebag-logic/tsn-c-stack) | ADP, ACMP, MAAP and the wire layer | [`milan-fpga.pin`](../milan-linux/milan-fpga.pin) |
| lwSRP | its public headers only | [`milan-fpga.pin`](../milan-linux/milan-fpga.pin) |
| [flexPTP fork](https://github.com/kebag-logic/flexPTP) | `flexptpd`, the gPTP end station | [`flexptp.pin`](../br2-external/package/flexptp-gptp/flexptp.pin) |

Moving a pin is a reviewed change. Each pin file names its own checks.

## milan-fpga and this BSP

| | milan-fpga | This BSP |
|---|---|---|
| Runs on | an FPGA soft core | Linux on the AM62x |
| Control firmware | built for the soft core | the same sources, built by [milan-linux](../milan-linux/README.md) |
| Media path | FPGA fabric | `milan-mediad` and the UAC2 gadget |
| gPTP | in the fabric and firmware | `flexptpd` |

## Matching guides

| Reader | This BSP | milan-fpga |
|---|---|---|
| Integrator | [Integrator guide](integrator/README.md) | [System integrator](https://github.com/kebag-logic/milan-fpga/blob/dev/docs/guides/SYSTEM_INTEGRATOR.md) |
| Manager | [Manager guide](manager/README.md) | [Project manager](https://github.com/kebag-logic/milan-fpga/blob/dev/docs/guides/PROJECT_MANAGER.md) |
| Developer | [Developer guide](developer/README.md) | [Implementation developer](https://github.com/kebag-logic/milan-fpga/blob/dev/docs/guides/IMPLEMENTATION_DEVELOPER.md) |
| Findings | [Findings](findings/README.md) | [Findings](https://github.com/kebag-logic/milan-fpga/blob/dev/docs/findings/README.md) |

## Where a fix belongs

| The fault is in | Fix it in |
|---|---|
| Firmware shared with the FPGA build | milan-fpga, then move the pin |
| The Linux port of that firmware | `milan-linux` here, as a patch if needed |
| gPTP | the flexPTP fork, or a patch here |
| Kernel, init, image | this BSP |

The MAAP re-probe of the held range after a link return (`milan-linux/patches/milan-fpga/0022`) is such a patch. [Finding 2](findings/02-adp-at-link-up.md)'s link-up repeats were one until 4.0.3 dropped them.

## References

| Source |
|---|
| [milan-fpga pin](../milan-linux/milan-fpga.pin) |
| [milan-linux README](../milan-linux/README.md) |
| [flexPTP pin](../br2-external/package/flexptp-gptp/flexptp.pin) |
| [milan-linux patches](../milan-linux/patches/milan-fpga) |
| [milan-fpga documentation](https://github.com/kebag-logic/milan-fpga/blob/dev/docs/README.md) |
