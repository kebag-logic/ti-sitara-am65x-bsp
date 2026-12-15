# Manager guide

How to read the release page and the board's numbers.

No engineering background is needed.

![Where to read each number](../diagrams/where-to-read.svg)

*Figure 1. Each number and the place to read it.*

| Page | Answers |
|---|---|
| [Release page](release-page.md) | Which version is this? Did it pass? What is still open? |
| [Live numbers](live-numbers.md) | Is this board healthy right now? |
| [Milan counters](milan-counters.md) | What do the network counters say? |
| [CPU speed](cpu-frequency.md) | Does the processor keep its full speed? Is the board too hot? |

## Words used in this guide

| Word | One-line meaning | Source |
|---|---|---|
| AVB, Milan | audio over Ethernet with reserved bandwidth; Milan is its strict profile | [Product](../integrator/product.md) |
| Entity | one device as the network sees it, here the bridge | [USB entity visibility](../usb-entity-visibility.md) |
| Controller app | software on a computer that lists and connects entities | [Windows hosts](../windows-hosts.md) |
| gPTP | the protocol that gives every device the same time | [flexptpd README](https://github.com/kebag-logic/flexPTP/blob/a5abe9d953ce4e17b974e1460eadcf5ea7ce7fe5/linux/README.md) |
| Grandmaster | the device whose clock the whole network follows | [flexPTP best master selection](https://github.com/kebag-logic/flexPTP/blob/a5abe9d953ce4e17b974e1460eadcf5ea7ce7fe5/src/flexptp/gptp_bmca.c#L145) |
| Lock | the board's clock agrees with the grandmaster within 100 ns | [lock limit](https://github.com/kebag-logic/flexPTP/blob/a5abe9d953ce4e17b974e1460eadcf5ea7ce7fe5/src/flexptp/ptp_defs.h#L144) |
| Time error | how far the board's clock is from the grandmaster, in ns | [`milan_dp.c`](../../milan-linux/src/milan_dp.c#L66) |
| ns, ppb | nanosecond, a billionth of a second; parts per billion | |
| AAF, CRF | the audio stream format; the clock reference stream format | [milan-linux README](../../milan-linux/README.md) |
| bcdDevice | the version number a computer sees on the USB device, `0x4000` for 4.0.0 | [Versioning](../versioning.md#usb-device-revision) |
| usb0 | the USB network link that carries control messages | [USB control bridge](../control-relay.md) |

## Who to call

| Role | Call them for |
|---|---|
| Integrator | the image, updates, board versions |
| Network administrator | cables, switches, the grandmaster |
| Developer | traces, counters that keep growing, defects |

Developers start from the [developer guide](../developer/README.md).

## References

| Source |
|---|
| [Integrator guide](../integrator/README.md) |
| [Developer guide](../developer/README.md) |
| [Findings](../findings/README.md) |
| [Latest release page](https://github.com/kebag-logic/ti-sitara-am65x-bsp/releases/latest) |
