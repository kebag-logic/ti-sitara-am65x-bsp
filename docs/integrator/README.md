# Integrator guide

Build, configure, verify and port the USB-to-Milan bridge image.

Start with the product page, then your task.

| Page | Read it to |
|---|---|
| [Product](product.md) | learn what the board does and what runs on it |
| [Image build](image-build.md) | build, pin, sign and version an image; the factory card and root login |
| [Rebuilding a release](../build/reproducible-build.md) | rebuild a release from its tag and prove the bytes match |
| [Invariants](invariants.md) | find the file that enforces each owner rule |
| [Porting to SK-AM62B-P1](porting-sk-am62b.md) | plan a port to TI's starter kit |
| [Bring-up checklist](bring-up-sk-am62b.md) | verify every rule on the new board |

Other guides:

| Guide | For |
|---|---|
| [Manager guide](../manager/README.md) | reading release pages and live numbers |
| [Developer guide](../developer/README.md) | tracing, diagnostics and offline tests |
| [Findings](../findings/README.md) | defects found and fixed, with timing diagrams |
| [Related project](../related-projects.md) | how this BSP uses the milan-fpga project |

## References

| Source |
|---|
| [Documentation index](../README.md) |
| [Buildroot external tree](../build/buildroot.md) |
| [Versioning](../versioning.md) |
