# Loader sources

[Board configurations](config-map.md) select the R5 and A53 defconfigs. [Boot flow](boot-flow.md) shows where each loader runs.

| Target | Source and limitation |
|---|---|
| `make loaders-pb2` | BeagleBoard fork in `u-boot-pb` |
| `make loaders-sk` | Same fork, EVM defconfigs and [pinned dependencies](../../res/uboot/loaders.pin) |
| `make loaders-myir` | `u-boot-official` with the MYIR port. [fetch.sh](../../fetch.sh) fetches upstream v2026.04. Supply the port separately for the two `myc_am62x` defconfigs. |

For a factory card use the [release loaders](reproducible-build.md#build-from-the-tag). Check the [silicon variant](../boards/silicon.md) before considering a replacement.
