# AM62x silicon: GP, HS-FS, HS-SE — and which bootloader each one takes

K3 parts ship in one of three *device types*, and the boot ROM will only accept a
`tiboot3.bin` packaged for the one in front of it.

| Device type | Authenticates? | Customer keys in eFuse? | Our payloads encrypted? |
|---|---|---|---|
| **GP** — General Purpose | no | n/a | no |
| **HS-FS** — High Security, Field Securable | yes, but against *any* key | **no** | **no** |
| **HS-SE** — High Security, Security Enforced | yes, against your fused key | yes, one-way | no (unless you add it) |

U-Boot's `doc/board/ti/k3.rst` describes HS-FS as follows, paraphrased:

HS-FS (High Security - Field Securable) is the state of a K3 device before it has been eFused with customer security keys.

HS-FS authentication can function as in HS-SE.

Without customer keys to verify signatures, certificates signed with any key pass authentication.

**HS-FS is the "secure but no encryption and no keys" configuration**, and it is
what this BSP targets on every HS board. Concretely:

* The chain is **signed, never encrypted**. The only encrypted thing anywhere is TI's *own* firmware blob (`ti-fs-firmware-am62x-hs-fs-enc.bin`), which TI ships that way and the ROM decrypts with TI's key.

  Our SPL, ATF, OP-TEE, DM and U-Boot go in as plain signed images.
* The signing key is **U-Boot's in-tree demo key**, `arch/arm/mach-k3/keys/custMpk.pem`.

  `arch/arm/dts/k3-binman.dtsi` copies it into the build directory, binman signs with it, and on HS-FS the ROM accepts it because no customer hash is fused.

  The resulting certificate reads `CN=TI Support` and carries a 30-day validity window — harmless, because ROM/TIFS have no clock and do not check dates.
* **No `TI_SECURE_DEV_PKG` is needed**, and none is used here. That variable is
  for the legacy signing path; everything on these boards goes through binman.
* Nothing here fuses anything.

  Moving to HS-SE permanently burns your MPK hash into eFuse. Avoid doing this accidentally: the demo key stops working immediately.

## What this BSP actually flashes

| Board | Device type | `tiboot3.bin` from | `tispl.bin` / `u-boot.img` from |
|---|---|---|---|
| MYIR MYD-YM62X | GP | `tiboot3-am62x-gp-myc-am62x.bin` | `tispl.bin` / `u-boot.img` |
| TI SK-AM62B-P1 | HS-FS | `tiboot3-am62x-hs-fs-evm.bin` | `tispl.bin` / `u-boot.img` |
| BeagleBoard PocketBeagle 2 | HS-FS | `tiboot3-am62x-hs-fs-evm.bin` | `tispl.bin` / `u-boot.img` |

On **PocketBeagle 2** there is no choice to get wrong: BeagleBoard's `arch/arm/dts/k3-am6232-pocketbeagle2-binman.dtsi` defines only two R5 images, `tiboot3-am62x-hs-evm.bin` (HS-SE) and `tiboot3-am62x-hs-fs-evm.bin` (HS-FS), and symlinks `tiboot3.bin` to the HS-FS one.

It builds no GP image. An earlier revision incorrectly called PocketBeagle 2 a GP board; the missing GP image contradicts that claim.

On **HS-FS and HS-SE you flash the signed `tispl.bin` and `u-boot.img`**, not the `tispl.bin_unsigned` / `u-boot.img_unsigned` twins sitting next to them in the same directory.

`doc/board/ti/k3.rst` names the `_unsigned` pair for GP; GP silicon does not enforce authentication either way, and this BSP's MYIR chain uses the signed pair in practice.

Watch the **`tiboot3.bin` symlink**: binman points it at whichever variant the board file declares, which is not always the one you want.

On the MYIR board `k3-myc-am62x-dev-binman.dtsi` symlinks it to the **hs-fs** image even though the silicon is GP, so `build-spare-sd.sh` names the gp file explicitly.

On the SK and PocketBeagle 2 the symlink happens to be right — but name the file anyway.

Flashing the wrong variant fails **silently**: the ROM rejects the image before
the UART comes up, so the board looks dead rather than printing an error.

Check the selected variant against the [board configuration](../build/config-map.md) and the [pinned loaders](../build/reproducible-build.md).
