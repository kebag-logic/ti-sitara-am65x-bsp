# Loader sources

[Board configurations](config-map.md) select the R5 and A53 defconfigs. [Boot flow](boot-flow.md) shows where each loader runs.

| Target | Source and limitation |
|---|---|
| `make loaders-pb2` | BeagleBoard fork in `u-boot-pb` |
| `make loaders-sk` | Same fork, EVM defconfigs and [pinned dependencies](../../res/uboot/loaders.pin) |
| `make loaders-myir` | `u-boot-official` with the MYIR port. [fetch.sh](../../fetch.sh) fetches upstream v2026.04. Supply the port separately for the two `myc_am62x` defconfigs. |

For a factory card use the [release loaders](reproducible-build.md#build-from-the-tag). Check the [silicon variant](../boards/silicon.md) before considering a replacement.

## Host prerequisites for loaders and MYIR

Build loaders on the host. The [release container](container.md) covers the shared kernel and root filesystem. For the MYIR kernel use the first row and the [vendor DTB](install-kernel.md).

| Task | Arch packages | Debian or Ubuntu packages |
|---|---|---|
| Kernel and common tools | `base-devel git bc dtc python openssl aarch64-linux-gnu-gcc` | `build-essential git bc device-tree-compiler python3 libssl-dev gcc-aarch64-linux-gnu bison flex pkg-config` |
| Loaders and binman | `swig gnutls openssl-3 python-setuptools python-pyelftools python-jsonschema yamllint` | `swig libgnutls28-dev python3-dev python3-setuptools python3-pyelftools python3-jsonschema yamllint gcc-arm-linux-gnueabihf` |
| Card tools | `mtools e2fsprogs util-linux` | `mtools e2fsprogs util-linux` |

[build.sh](../../build.sh) expects `CC64=aarch64-linux-gnu-` and `CC32=arm-none-linux-gnueabihf-`. The R5 and OP-TEE builds need the 32-bit compiler.

On Arch put the Arm GNU Linux hard-float toolchain's `bin` directory on `PATH`. On Debian or Ubuntu pass `CC32=arm-linux-gnueabihf-` to any `loaders-*` target, for example `make loaders-sk CC32=arm-linux-gnueabihf-`.

Check binman's Python environment with `python3 -c 'import setuptools, elftools, jsonschema, yamllint'`. A missing import names the dependency to install.

| Symptom | Action |
|---|---|
| `Unknown entry type 'ti-board-config'` | Check `yamllint` in the interpreter running binman. For missing `pkg_resources` check the [binman fix](../../res/uboot/fix-binman-pkg-resources.sh) run by the loader build. |
| `PyInt_AsLong` or `PyString_FromString` undeclared | Check that the [pylibfdt fix](../../res/uboot/fix-pylibfdt-swig.sh) ran on the selected U-Boot tree before regenerating SWIG bindings. |
| Undefined `ENGINE_*` symbols | Check `pkg-config --modversion libcrypto`. With OpenSSL 4 the script looks for OpenSSL 3 for U-Boot tools. |
| Missing `pahole` | Check `CONFIG_DEBUG_INFO_BTF` in the kernel configuration. BTF generation needs pahole. |
| Loop device setup fails after a host kernel update | Check `uname -r` against installed modules. Boot the matching kernel and retry the [card preflight](../../build-spare-sd-ab.sh). |
| Missing `mformat` | Install `mtools`. The card builder relies on the full FAT sector count for ROM boot. |
