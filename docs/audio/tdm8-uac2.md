# TDM8 (8 in / 8 out) → USB Audio Class 2.0 gadget on the MYIR AM6254

Historical guide: versions, deployment state, and validation claims below describe the original setup. Recheck them against your checkout and hardware before use.

Run repository commands from the repository root. Replace [uppercase placeholders](../README.md#placeholders) with your own configuration; recorded observations are not new validation.

Stream an 8-channel-in / 8-channel-out TDM8 link into a **USB Audio Class 2.0 device** that the AM62x presents on its USB-C OTG port.

The TDM8 peer is the Kebag-Logic AVB **FPGA**; it has no control bus and owns the audio oscillator.

```
  FPGA  ──8 slots──▶ MCASP1_AXR2 ──▶ hw:TDM8 capture  ──alsaloop──▶ gadget playback ──USB IN ──▶ host
  FPGA  ◀─8 slots─── MCASP1_AXR0 ◀── hw:TDM8 playback ◀─alsaloop─── gadget capture  ◀─USB OUT─── host
        ◀─BCLK 12.288 MHz ── FSYNC 48 kHz ──  (FPGA is bit-clock and frame master)
```

Read [MYIR AM62x hardware facts](../boards/myir-am62x.md) first for the board, and [Kernel installation](../build/install-kernel.md)
for the kernel build/deploy conventions this reuses.

---

## 1. Which I/O to use — **McASP1 on the J11 expansion header**

J11 is the 2×15 "8 bit GPMC" header on the MYD-YM62X baseboard (Foxconn `13201215CNG4M80T01`, 2.54 mm pitch — mates with any 30-way IDC socket).

Every GPMC0 *control* pin on it doubles as a **MCASP1** signal at **pad mux mode 2**, which is exactly the four-wire TDM8 link plus power and ground on one connector.

### J11 as wired on the baseboard

```
                J11 — 2x15, 2.54 mm, Foxconn 13201215CNG4M80T01
         (numbering per the schematic symbol: odd left, even right;
          confirm which end is pin 1 on the board silkscreen before plugging in)

   TDM8 use              net                pin       pin  net
   --------------------  -----------------  ---     ---   --------------------
   3V3 rail              VDD_3V3              1 [o|o]  2   VDD_5V
 * GND                   GND                  3 [o|o]  4   GND
   spare: AXR3           GPMC0_CLK            5 [o|o]  6   GPMC0_AD0/BOOTMODE00
                         GPMC0_CSn0           7 [o|o]  8   GPMC0_AD1/BOOTMODE01
 * AXR0   SoC  -> FPGA   GPMC0_WEn            9 [o|o] 10   GPMC0_AD2/BOOTMODE02
   spare: AXR1           GPMC0_OEn_REn       11 [o|o] 12   GPMC0_AD3/BOOTMODE03
 * GND                   GND                 13 [o|o] 14   GND
 * AFSX   FPGA -> SoC    GPMC0_WAIT0         15 [o|o] 16   GPMC0_AD4/BOOTMODE04
 * AXR2   FPGA -> SoC    GPMC0_ADVn_ALE      17 [o|o] 18   GPMC0_AD5/BOOTMODE05
                         GPMC0_DIR           19 [o|o] 20   GPMC0_AD6/BOOTMODE06
 * ACLKX  FPGA -> SoC    GPMC0_BE0n_CLE      21 [o|o] 22   GPMC0_AD7/BOOTMODE07
 * GND                   GND                 23 [o|o] 24   GND
                         NC                  25 [o|o] 26   NC
                         NC                  27 [o|o] 28   NC
                         NC                  29 [o|o] 30   NC

   *  = the six pins to wire.
   Pins 6,8,10,12,16,18,20,22 are BOOTMODE00..07 straps — leave them unconnected.
```

### The cable

Six conductors. Nothing else on J11 needs to be touched.

| Wire | J11 pin | SoC signal | FPGA side | Direction |
|------|---------|------------|-----------|-----------|
| 1 | **21** | `MCASP1_ACLKX` | bit clock out, 12.288 MHz | FPGA → SoC |
| 2 | **15** | `MCASP1_AFSX` | frame sync out, 48 kHz | FPGA → SoC |
| 3 | **17** | `MCASP1_AXR2` | serial data out, 8 slots | FPGA → SoC |
| 4 | **9**  | `MCASP1_AXR0` | serial data in, 8 slots | SoC → FPGA |
| 5 | **13** | `GND` | ground | — |
| 6 | **23** | `GND` | ground | — |

J11-1 (+3V3) and J11-2 (+5V) are baseboard rails; only draw from them if the
FPGA carrier's budget is known — they are not fused on the MYD side.

### Full pad mapping

| Signal (SoC side)        | J11 | SoM pin | AM62 ball | Pad offset | Mux | Pad name         | SoC dir |
|--------------------------|-----|---------|-----------|------------|-----|------------------|---------|
| `MCASP1_ACLKX` — BCLK    | 21  | L34     | M24       | `0x0090`   | 2   | `GPMC0_BE0n_CLE` | **in**  |
| `MCASP1_AFSX`  — FSYNC   | 15  | L35     | U23       | `0x0098`   | 2   | `GPMC0_WAIT0`    | **in**  |
| `MCASP1_AXR0`  — SoC→FPGA| 9   | L42     | L25       | `0x008c`   | 2   | `GPMC0_WEn`      | **out** |
| `MCASP1_AXR2`  — FPGA→SoC| 17  | L48     | L23       | `0x0084`   | 2   | `GPMC0_ADVn_ALE` | **in**  |
| `GND`                    | 3, 4, 13, 14, 23, 24 | — | — | — | — | — | — |
| `+3V3` rail              | 1   | —       | —         | —          | —   | —                | out     |
| `+5V` rail               | 2   | —       | —         | —          | —   | —                | out     |

Two more MCASP1 serializers are on the same header if you ever want a second
TDM pair (16×16 over two lanes):

| Spare        | J11 | SoM pin | Ball | Pad offset | Mux | Pad name        |
|--------------|-----|---------|------|------------|-----|-----------------|
| `MCASP1_AXR1`| 11  | L40     | L24  | `0x0088`   | 2   | `GPMC0_OEn_REn` |
| `MCASP1_AXR3`| 5   | 120     | P25  | `0x007c`   | 2   | `GPMC0_CLK`     |

Sources: `docs/HardwareFiles/MYC-YM62X-PinList-V1.0.xlsx` (SoM pin ↔ ball ↔ mux),
`docs/HardwareFiles/SCH&PCB/MYB-Y62X-V10.pdf` sheet 12 (J11 net list), and the
AM62x pad-offset comments in mainline `k3-am625-beagleplay.dts`. The ball names
agree across all three.

### Electrical notes — read before wiring

* **3V3 I/O.** Every GPMC0 pad on J11 is a 3.3 V bank. Level-match the FPGA side;
  do not drive 1V8-only pins at 3V3 or vice-versa.
* **`JP2` must be OPEN.** `SoC_GPMC0_WAIT0` (our FSYNC, J11-15) is also wired through `R571` 22 Ω and jumper **JP2** to `LVDS0_TP_PEN` on the LVDS connector.

  The schematic note reads *"JP2 & JP3 Connect: LVDS / JP2 & JP3 Disconnect: GPMC"*. Leave JP2 disconnected, or FSYNC carries a stub to the LVDS header.

  (`JP3`/`GPMC0_DIR` is the same story but we do not use that pin.)
* **None of the four TDM8 pins is a boot strap.** `GPMC0_CLK`, `WEn`, `OEn_REn`, `WAIT0`, `ADVn_ALE` and `BE0n_CLE` have an empty Bootstrap column in the MYIR pin list.

  By contrast **`GPMC0_AD0..AD7` on J11 (pins 6,8,10,12,16,18,20,22) are `BOOTMODE00..07`** — never let the FPGA drive those while the board is in reset.
* **Signal integrity.** BCLK is 12.288 MHz on a pin header.

  Keep ribbon length ≤15 cm and place a 22–33 Ω series resistor at each driver.

  Use ground pins J11-13/14 beside the signals, rather than only the end pins.

### Why not McASP0 or McASP2

* **McASP0** is consumed on the baseboard.

  `SoC_MCASP0_ACLKX/AFSX/AXR0/AXR1` (SoM L13–L16) land on a **74CBTLV3257PW** 4-bit 2:1 bus mux driven by `AUDIO_SEL`/`JP1`, which routes them either to the SII9022 HDMI I2S or to the SGTL5000 codec.

  Its other pins (`MCASP0_AFSR/ACLKR/AXR2/AXR3`, SoM L7/L8/L11/L12) are wired as UART1. Nothing reaches a header.
* McASP2 exposes eight data lanes on J11 (`GPMC0_AD0..AD7`, mux 3), but no clock pair.

  `MCASP2_ACLKX/AFSX` appear only on:

  - `GPMC0_AD12/AD13`, absent from J11.
  - RGMII2 pins, used by the AVB Ethernet port.
  - `UART0_RTSn/CTSn`, used for baseboard `LVDS1_I2C_SDA/SCL`.

  And those eight lanes are the BOOTMODE straps.

### USB side

The gadget binds the **USB-C OTG port (J15/J10)**, UDC `31000000.usb`. This board
has **no USB3 PHY** — the gadget runs USB 2.0 high-speed, which is plenty:

```
8 ch × 4 B × 48 000 Hz = 1.536 MB/s per direction = 192 B per 125 µs microframe
```

against 1024 B/microframe for a single high-speed isochronous endpoint (~19 %).
Even 8 ch × 32 bit × 96 kHz fits.

---

## 2. The clock and framing contract with the FPGA

The FPGA is **bit-clock and frame master**.

That is deliberate: no `AUDIO_EXT_REFCLK` / MCLK pad reaches J11, so the AM62x cannot hand the FPGA a master clock, and a local oscillator on the FPGA gives the better jitter anyway.

| | |
|---|---|
| MCLK        | FPGA-local (typically 24.576 MHz). **Not wired to the SoC.** |
| BCLK (ACLKX)| `rate × slots × slot_width` = 48 000 × 8 × 32 = **12.288 MHz**, FPGA → SoC |
| FSYNC (AFSX)| **48 kHz**, FPGA → SoC |
| Framing     | `dsp_a`: FSYNC is a **1-BCLK-wide pulse**; slot 0 starts **one BCLK after** the FSYNC edge; MSB first |
| Slots       | 8 × 32 bit; 24 valid bits left-justified in each slot (`S32_LE`) |

If the FPGA emits slot 0 *on* the FSYNC edge instead, switch the device tree to
`simple-audio-card,format = "dsp_b"`. If FSYNC is active low, add
`simple-audio-card,frame-inversion`. Both live in
`res/tdm8/k3-am625x-myd-6254-tdm8.dtsi`.

**The rate is whatever the FPGA clocks.** McASP is a slave here; nothing in ALSA can force 48 kHz onto the wire.

`TDM8_RATE` in `/etc/tdm8/tdm8.env` only tells the software what to expect — it must match the FPGA build.

McASP runs in **synchronous** mode (no `ti,async-mode`), because `ACLKR`/`AFSR` have no pad on J11: receive is clocked from the transmit clock domain.

A side-effect is that both directions must use the same rate, channel count and sample width — which is what the bridge wants anyway.

---

## 3. What this adds to the BSP

| File | Role |
|---|---|
| `res/tdm8/kl-tdm8-dummy.c` | ASoC codec-side DAI shim for a control-less 8-slot TDM peer. Mainline has no generic multichannel equivalent of `linux,spdif-dit`, and ASoC will not build a DAI link without a codec. Compatible `kebag-logic,tdm8-dummy`. |
| `res/tdm8/apply-tdm8-kernel.sh` | Idempotently copies the shim into `linux/sound/soc/codecs/`, registers it in `Kconfig` + `Makefile`, and applies every `res/tdm8/patches/*.patch`. Survives a re-clone of `linux/`. |
| `res/tdm8/patches/` | SoC-level kernel patches this BSP needs on any AM62x, applied in lexical order by the script above. Currently one: the BCDMA cyclic-RX fix, without which capture dies after one period (below). |
| `res/tdm8/k3-am625x-myd-6254-tdm8.dtsi` | The device-tree delta: McASP1 pinmux, McASP1 node, the codec node and the `simple-audio-card`. |
| `res/tdm8/mk-tdm8-dtb.py` | Injects that delta into the **vendor blob** and emits `k3-am625x-myd-6254-tdm8.dtb`. The vendor blob is never modified. |
| `res/kl-tdm8-uac2.config` | Kernel config fragment. |
| `build-tdm8-uac2.sh` | The recipe: `fetch → shim → config → dtb → build → {deploy \| stage}`. |
| `br2-external/board/common/.../usr/sbin/tdm8-uac2.sh` | Builds the 8×8 UAC2 (+ECM) gadget and runs the alsaloop bridge. Board-independent, so it lives in the **shared** overlay (see below). |
| `br2-external/board/myir-am62x/.../etc/tdm8/tdm8.env` | Runtime tunables, including the `TDM8_ENABLE` master switch. Per board. |
| `br2-external/board/common/.../etc/init.d/S99usb_gadgets` | Dispatches on `TDM8_ENABLE`; `no` keeps the exact gadget the safe-update/RAUC flow has always built. Shared. |
| `br2-external/.../post-build.sh` | Also chmods `tdm8-uac2.sh` and bakes `$KL_MODDIR` (default `.kstage-tdm8/lib/modules`) into the rootfs image. |
| `br2-external/configs/myir_am62x_avb_defconfig` | Adds `alsaloop`, `amixer`, `libsamplerate`. |
| `build-spare-sd.sh`, `build-spare-sd-ab.sh`, `build-rauc-bundle.sh` | Gained `KIMG_NAME` / `ROOTTAR` / `KIMG` / `DTB` / `DTB_NAME` overrides so the TDM8 kernel and device tree can go into an image. `build-spare-sd.sh` also takes `BOOTSRC` / `UBOUT` / `R5_NAME` so a second board can pass its own boot chain. Defaults are unchanged. |

The rootfs overlay is split in two since the TI SK-AM62B-P1 was added; see [TI SK-AM62B TDM8 and UAC2](tdm8-sk-am62b.md).

The split: `br2-external/board/common/rootfs-overlay` holds the board-independent gadget/bridge scripts and `br2-external/board/myir-am62x/rootfs-overlay` keeps everything MYIR-specific (AVB, RAUC, `fw_env.config`, `tdm8.env`, network).

`BR2_ROOTFS_OVERLAY` in `myir_am62x_avb_defconfig` lists both, board-specific last — **re-run the defconfig**, a stale Buildroot `.config` still points at the old single path and silently produces a rootfs with no `tdm8-uac2.sh`.

### The BCDMA cyclic-RX kernel patch

`res/tdm8/patches/0001-dmaengine-ti-k3-udma-count-bcdma-cyclic-rx-static-tr-z-in-bursts.patch` is a
fix in `drivers/dma/ti/k3-udma.c`. Without it an 8-channel capture
dies after exactly one period with `read error: Input/output error`, whatever
the period size, on every AM62x board in this BSP.

On a BCDMA `DEV_TO_MEM` cyclic channel the upstream driver programs the PDMA static TR Z (`BSTCNT`) in elements, but the PDMA counts it in bursts of `elcnt` elements.

The two agree only while `elcnt` is 1.

These boards set `rx-num-evt = <32>`, requesting 32-word McASP bursts.

The PDMA closes a packet every 32 periods, but every period's last TR carries EOP. The cyclic TR descriptor therefore retires after the first period.

The patch computes Z per period in bursts, matching the packet-mode branch. It retains EOP on every RX period, allowing BCDMA RX teardown to finish.

The first version of this fix (kernel build `#5`, 2026-09-17) took EOP off RX instead.

Capture ran, but every capture stop then timed out in `udma_synchronize()` (`chan<N> teardown timeout!`) and fell back to the hard channel reset.

The alsaloop bridge restarts capture on every xrun, and on the PocketBeagle 2 that left CPU 0 in an interrupt livelock (RCU stall) seconds after the bridge started.

This version (build `#6`, 2026-09-28) ran the bridge for 30 minutes with one teardown completion per capture stop and no stall.

`res/tdm8/apply-tdm8-kernel.sh` stages it with the codec shim, so every phase that builds a kernel applies it first: it is not a manual step, and nothing is committed into the `linux` submodule.

Proof on the board:

```sh
arecord -D hw:TDM8,0 -c8 -f S32_LE -r48000 -d3 /tmp/c.wav
ls -l /tmp/c.wav        # exit 0 and exactly 4608044 bytes
```

**No stop-time residue.** With this version a capture stop completes its teardown.

A `chan<N> teardown timeout!` at stop, or an RCU stall on CPU 0 soon after the bridge starts, means the kernel still carries the build `#5` workaround: rebuild from the current `res/tdm8/patches/` and redeploy.

[PocketBeagle 2 TDM8 and UAC2, section 3](tdm8-pb2.md#3-what-this-adds-to-the-bsp) has the full write-up.

### Why a device-tree *injector* and not a `.dtbo` overlay

Mainline has no MYIR DTS; the board boots a vendor binary, and that binary carries **no `__symbols__`**.

A `.dtbo` therefore cannot reference the McASP node by label, and the raw-phandle workaround breaks because `fdtoverlay` renumbers overlay-local phandles.

So `mk-tdm8-dtb.py` decompiles the vendor blob, injects the sections at their absolute node paths with phandles allocated above the blob's highest (`0x58` → `0x59..0x5c`), and recompiles.

The result is a **new** file; the original `k3-am625x-myd-6254.dtb` stays on the boot partition as the fallback entry's `fdt`.

Verify the delta at any time:

```sh
./build-tdm8-uac2.sh dtb
diff <(dtc -q -I dtb -O dts res/spare-sd/boot/ti/k3-am625x-myd-6254.dtb) \
     <(dtc -q -I dtb -O dts res/tdm8/k3-am625x-myd-6254-tdm8.dtb)
```

It should be exactly 40 lines: the pinmux phandle, the McASP1 properties, and the
two new root nodes.

### The kernel config delta is tiny

The board's running config already has `SND_SOC_DAVINCI_MCASP`, `SND_SIMPLE_CARD`, `USB_DWC3_AM62`, `USB_F_UAC2`, `USB_U_AUDIO`, `USB_CONFIGFS_F_UAC2` and `USB_CONFIGFS_ECM` as modules. The only genuinely new symbol is `CONFIG_SND_SOC_KL_TDM8_DUMMY`.

The fragment also pins `CONFIG_LOCALVERSION="-tdm8"` and turns `LOCALVERSION_AUTO` off so `uname -r` reads `7.1.0-tdm8` and this kernel's `/lib/modules` never collides with the `7.1.0-dirty` tree already on the board.

---

## 4. Build and deploy to a live board

```sh
# one shot: clone v7.1, add the shim, config, build the DTB, build, deploy
./build-tdm8-uac2.sh all

# or step by step
./build-tdm8-uac2.sh shim      # kl-tdm8-dummy.c into linux/ + Kconfig/Makefile,
                               # and res/tdm8/patches/*.patch into the tree
./build-tdm8-uac2.sh config    # board's /proc/config.gz + res/kl-tdm8-uac2.config
./build-tdm8-uac2.sh dtb       # vendor blob -> k3-am625x-myd-6254-tdm8.dtb
./build-tdm8-uac2.sh build     # shim again, then Image.gz + modules -> .kstage-tdm8/
./build-tdm8-uac2.sh deploy    # scp + a new extlinux label, originals kept
```

Env: `KVER` (default `v7.1`), `BOARD` (ssh alias, default `board`), `JOBS`,
`CROSS_COMPILE` (default `aarch64-linux-gnu-`), `BASE_DTB`.

`BASE_DTB` defaults to `res/spare-sd/boot/ti/k3-am625x-myd-6254.dtb`, which is
**gitignored** - on a fresh clone, pull the blob the board actually boots first:

```sh
ssh TARGET 'mount -o ro /dev/mmcblk1p1 /mnt/bootp; \
  cat /mnt/bootp/ti/k3-am625x-myd-6254.dtb; umount /mnt/bootp' > /tmp/base.dtb
BASE_DTB=/tmp/base.dtb ./build-tdm8-uac2.sh dtb
```

`config` pulls `/proc/config.gz` from the board and falls back to
`res/board-running.config` when the board is unreachable. It then asserts that
`SND_SOC_KL_TDM8_DUMMY`, `SND_SIMPLE_CARD`, `SND_SOC_DAVINCI_MCASP`,
`USB_F_UAC2` and `USB_CONFIGFS` survived `olddefconfig`.

`deploy` writes a **new** `extlinux.conf` with three labels and never removes a
working one:

```
default tdm8      -> Image-7.1.0-tdm8.gz + /ti/k3-am625x-myd-6254-tdm8.dtb
label   rebuilt   -> same kernel, original DTB (TDM8 off, everything else identical)
label   linux     -> the original Image.gz + original DTB
```

`prompt 1 / timeout 30` means the serial console can still pick `rebuilt` or
`linux` if the TDM8 tree misbehaves — there is no JTAG on this board.

This path leaves the rootfs alone. To also get `alsaloop`, `amixer` and
`libsamplerate` onto the board, rebuild the rootfs as in §5 and reflash, or
`scp` the binaries across for a quick test.

---

## 5. Build it into the image

`deploy` in §4 is for iterating on a board you can already `ssh` into. This
section produces an **image** that comes up with TDM8 working from a cold flash.

### The commands, in order

From the BSP root, and the numbers are the steps below, each of which says what it needs, produces and proves.

This is the MYIR sequence. For the other boards, see section 5 of [PocketBeagle 2 TDM8 and UAC2](tdm8-pb2.md#5-build-it-into-the-image) and [TI SK-AM62B TDM8 and UAC2](tdm8-sk-am62b.md#5-build-it-into-the-image).

Each names its build script, boot staging directory, and bootloader target.

```sh
# 0. host prerequisites - docs/build/prerequisites.md, and ./fetch.sh once for the sources
./build.sh MYIR                              # 1. bootloaders -> u-boot-official/out_myir
./build-tdm8-uac2.sh image                   # 2. kernel + patches + shim + DTB + modules
sed -i 's/^TDM8_ENABLE=no/TDM8_ENABLE=yes/' \
  br2-external/board/myir-am62x/rootfs-overlay/etc/tdm8/tdm8.env   # 3. start at boot
cd ../buildroot                              # 4. rootfs - MUST follow 2 and 3
make BR2_EXTERNAL=$(pwd)/../ti-sitara-am65x-bsp/br2-external myir_am62x_avb_defconfig
make
cd ../ti-sitara-am65x-bsp
ROOTTAR=../buildroot/output/images/rootfs.tar.gz \
KIMG_NAME=Image-7.1.0-tdm8.gz \
  ./build-spare-sd.sh res/spare-sd/spare-am62x-tdm8.img            # 5. the card image
sudo dd if=res/spare-sd/spare-am62x-tdm8.img of=/dev/sdX \
     bs=4M conv=fsync status=progress                              # 6. flash
```

Step 2 is where the codec shim **and** `res/tdm8/patches/*.patch` reach the
kernel tree; there is no separate patch step. On the board afterwards:

```sh
arecord -D hw:TDM8,0 -c8 -f S32_LE -r48000 -d3 /tmp/c.wav
ls -l /tmp/c.wav        # exit 0 and exactly 4608044 bytes
```

### Order matters — read this first

The steps are not independent.

Two steps incorporate earlier outputs. Running them out of order can produce an apparently valid image that silently fails:

```
  0  host prerequisites
        |
  1  bootloaders ......................... tiboot3 / tispl / u-boot.img
        |                                          \
  2  kernel + device tree + modules .......|        \
        |        -> .kstage-tdm8/lib/modules        |
        |        -> res/spare-sd/boot/              |
        |                    \                      |
  3  TDM8_ENABLE in the overlay            |        |
        |                     \            |        |
  4  rootfs (Buildroot) <------+-----------+        |
        |        -> rootfs.tar.gz  WITH modules,    |
        |           tdm8-uac2.sh, alsaloop          |
        |                                           |
  5  SD image / A/B image / RAUC bundle <-----------+
        |
  6  flash, boot, verify
```

| If you… | You get |
|---|---|
| run **4 before 2** | a rootfs with no `/lib/modules/7.1.0-tdm8` → the McASP and codec modules never load → **no `TDM8` ALSA card** |
| run **4 before 3** | `TDM8_ENABLE=no` baked in → nothing starts at boot (recoverable: edit `/etc/tdm8/tdm8.env` on the board) |
| run **5 before 4** | the image ships whatever old rootfs was lying around — this is the easy one to hit, because `build-spare-sd.sh` defaults to `res/spare-sd/rootfs.tar.gz`, a **stale board snapshot**, not the Buildroot output |
| run **5 before 1** | the script stops: missing `tiboot3-am62x-gp-myc-am62x.bin` |
| `make` in Buildroot without re-running the **defconfig** | no `alsaloop` → the bridge cannot start. Adding packages needs the config regenerated, not just a rebuild |

---

### Step 0 — host prerequisites

See [Host prerequisites and source trees](../build/prerequisites.md). For this pipeline specifically: an `aarch64-linux-gnu-`
toolchain, `bc`, `dtc`, `python3`, and — for step 5 — `sudo`, a loadable `loop`
module, `mtools`, `e2fsprogs` and `util-linux`.

```sh
grep -qw loop /proc/devices && command -v mformat >/dev/null && echo "step 5 will work"
```

### Step 1 — bootloaders (once per tree)

Skip if `u-boot-official/out_myir/` is already populated.

```sh
./build.sh MYIR
```

Produces `out_myir/r5/tiboot3-am62x-gp-myc-am62x.bin`, `out_myir/a53/tispl.bin`
and `out_myir/a53/u-boot.img`, which step 5 copies onto the boot partition.

### Step 2 — kernel, device tree, modules

```sh
./build-tdm8-uac2.sh image
```

`image` is `fetch → shim → config → dtb → build → stage`. It touches no board.

The `shim` phase is where **every** out-of-tree kernel change is staged: the codec shim into `sound/soc/codecs/`, and every `res/tdm8/patches/*.patch` into the kernel tree, the BCDMA cyclic-RX fix among them (section 3).

A re-clone or a kernel bump costs nothing, and a patch that no longer applies stops the build by name.

`build` runs it too, so `./build-tdm8-uac2.sh build` on its own cannot produce an unpatched `Image.gz`.

| Output | Path | Consumed by |
|---|---|---|
| kernel, compressed | `linux/arch/arm64/boot/Image.gz` | step 5 (a) |
| kernel, raw | `linux/arch/arm64/boot/Image` | step 5 (b), (c) |
| device tree | `res/tdm8/k3-am625x-myd-6254-tdm8.dtb` | step 5 |
| **modules `7.1.0-tdm8`** | `.kstage-tdm8/lib/modules/` | **step 4** |
| staged boot partition | `res/spare-sd/boot/` | step 5 (a) |

`stage` is non-destructive: kernels, DTBs and extlinux labels already in `res/spare-sd/boot/` are kept as fallback entries, and re-running replaces our own `tdm8`/`notdm8` labels rather than stacking duplicates.

The generated `extlinux.conf` defaults to `tdm8` and adds `notdm8` — same kernel, stock device tree — to separate a device-tree problem from a kernel problem without reflashing.

### Step 3 — decide whether TDM8 starts at boot

The overlay ships the feature **off** so an image built from this tree behaves
exactly as before. To have it come up by itself:

```sh
sed -i 's/^TDM8_ENABLE=no/TDM8_ENABLE=yes/' \
  br2-external/board/myir-am62x/rootfs-overlay/etc/tdm8/tdm8.env
```

This is a **rootfs overlay file**, so it must be set before step 4.

### Step 4 — rootfs (after 2 and 3)

```sh
cd ../buildroot
make BR2_EXTERNAL=$(pwd)/../ti-sitara-am65x-bsp/br2-external myir_am62x_avb_defconfig
make
cd ../ti-sitara-am65x-bsp
```

**Re-run the defconfig line even on an existing tree.** `alsaloop`, `amixer` and
`libsamplerate` were added to `myir_am62x_avb_defconfig`; a plain `make` against
an older `.config` will not pull them in. Check before building:

```sh
grep -c BR2_PACKAGE_ALSA_UTILS_ALSALOOP=y ../buildroot/.config   # must be 1
```

During image assembly `post-build.sh` then:

* `chmod 0755 usr/sbin/tdm8-uac2.sh`, `0644 etc/tdm8/tdm8.env`;
* copies **`$KL_MODDIR`** — default `<bsp>/.kstage-tdm8/lib/modules` — into
  `lib/modules/<release>/`, dropping the dangling `build`/`source` symlinks.

So the rootfs already carries the `7.1.0-tdm8` modules; nothing is `scp`'d after
flashing. Override with `KL_MODDIR=/path/to/lib/modules`, or `KL_MODDIR=none` to
skip module installation entirely.

A missing or stale `$KL_MODDIR` stops the build with "NO staged kernel modules"
or "STALE kernel modules"; `KL_MODDIR_OPTIONAL=1` turns either into a warning.

Stale means staged before the kernel tree last built its `Image.gz`. That tree is
`KL_KERNEL_TREE`, by default `$KSRC`, then `linux/`.

Output: `output/images/rootfs.tar.gz` and `rootfs.ext4`.

Confirm before moving on:

```sh
tar tzf ../buildroot/output/images/rootfs.tar.gz |
  grep -cE 'lib/modules/7\.1\.0-tdm8/.*(kl-tdm8-dummy|davinci-mcasp|simple-card)|usr/sbin/tdm8-uac2\.sh|etc/tdm8/tdm8\.env|usr/bin/alsaloop'
# expect 6 or more
```

### Step 5 — build the image

**Host note:** (a) and (b) write through a loop device, so they need `sudo`, a working `loop` module, `mtools` and `e2fsprogs`. The scripts preflight both and refuse to start otherwise.

On a rolling distro a kernel upgrade without a reboot removes `/lib/modules/$(uname -r)` and `losetup` then fails with a bare `failed to set up loop device: No such file or directory` — see [Host prerequisites and source trees, section 5](../build/prerequisites.md#5-gotchas).

**(a) Single-slot spare microSD** — bootloaders + kernel + rootfs, `dd`-able:

```sh
ROOTTAR=../buildroot/output/images/rootfs.tar.gz \
KIMG_NAME=Image-7.1.0-tdm8.gz \
  ./build-spare-sd.sh res/spare-sd/spare-am62x-tdm8.img
```

`ROOTTAR` is mandatory. Otherwise the script selects `res/spare-sd/rootfs.tar.gz`, a stale rootfs snapshot.

The resulting card boots the TDM8 kernel without TDM8 userspace or modules.

`KIMG_NAME` is only the presence check; the whole staged `res/spare-sd/boot/` tree is copied, so the card boots `tdm8` by default with `notdm8`, `rebuilt` and `linux` selectable on the serial console.

**(b) A/B microSD** (safe-update P2a — MBR, two rootfs slots, U-Boot bootchooser):

```sh
DTB=res/tdm8/k3-am625x-myd-6254-tdm8.dtb \
MODDIR=.kstage-tdm8/lib/modules \
ROOTTAR=../buildroot/output/images/rootfs.tar.gz \
  ./build-spare-sd-ab.sh res/spare-sd/spare-am62x-ab-tdm8.img
```

`KIMG` defaults to `linux/arch/arm64/boot/Image`, which after step 2 *is* the TDM8 kernel.

The DTB lands in each slot as **`/boot/k3-am625x-myd-6254-71.dtb`** — that filename is hard-coded in `res/ab/boot.cmd`, so only the *content* changes; override `DTB_NAME` only if you edit `boot.cmd` to match.

**(c) RAUC bundle** — OTA onto a board already running the A/B layout:

```sh
DTB=res/tdm8/k3-am625x-myd-6254-tdm8.dtb \
MODDIR=.kstage-tdm8/lib/modules \
VERSION=tdm8-1 \
  ./build-rauc-bundle.sh res/rauc/myir-am62x-tdm8.raucb

scp res/rauc/myir-am62x-tdm8.raucb TARGET:/tmp/
ssh TARGET 'rauc install /tmp/myir-am62x-tdm8.raucb && reboot'
```

The bundle carries a whole slot (rootfs + `/boot/Image` + DTB + modules), so the inactive slot gets the TDM8 kernel and the bootchooser rolls back on its own if it fails to boot.

See [A/B updates and recovery design](../build/safe-update.md).

(b) and (c) derive the module directory name from the Image itself (`strings … 'Linux version'`).

Pinning `CONFIG_LOCALVERSION="-tdm8"` is what makes that reliable — with the board config's default `LOCALVERSION_AUTO=y` the release picks up a git hash and `-dirty`, and `modprobe` then fails on a `uname` mismatch.

### Step 6 — verify, then flash

Check the image before committing it to a card:

```sh
IMG=res/spare-sd/spare-am62x-tdm8.img

# boot partition: bootloaders + the TDM8 kernel + the TDM8 device tree
mdir -i $IMG@@1048576 ::
mdir -i $IMG@@1048576 ::/ti
mtype -i $IMG@@1048576 ::/extlinux/extlinux.conf | head -5     # default tdm8

# the device tree really is the TDM8 one
dtc -q -I dtb -O dts res/spare-sd/boot/ti/k3-am625x-myd-6254-tdm8.dtb |
  sed -n '/audio-controller@2b10000 {/,/^\t\t};/p'
# -> status = "okay"; tdm-slots = <0x08>; serial-dir = <0x01 0x00 0x02 0x00 ...>

# kernel release matches the module directory name
strings linux/arch/arm64/boot/Image | grep -m1 'Linux version'   # 7.1.0-tdm8
ls .kstage-tdm8/lib/modules/                                     # 7.1.0-tdm8
```

Flash:

```sh
sudo dd if=$IMG of=/dev/sdX bs=4M conv=fsync status=progress
```

---

## 6. Bring-up

```sh
ssh TARGET
uname -r                                   # 7.1.0-tdm8
sed -i 's/^TDM8_ENABLE=no/TDM8_ENABLE=yes/' /etc/tdm8/tdm8.env

# start the FPGA clocking BCLK/FSYNC first - McASP is the slave and will not
# advance a single frame without them
/etc/init.d/S99usb_gadgets start
/usr/sbin/tdm8-uac2.sh status
```

What "good" looks like:

```sh
cat /proc/asound/cards
#  0 [TDM8       ]: simple-card - TDM8
#  1 [UAC2Gadget ]: UAC2_Gadget - UAC2_Gadget

# 8 channels, both directions, on the McASP card
aplay  -D hw:TDM8,0 --dump-hw-params /dev/zero 2>&1 | grep -E 'CHANNELS|RATE|FORMAT'
arecord -D hw:TDM8,0 --dump-hw-params -d1 /dev/null 2>&1 | grep -E 'CHANNELS|RATE|FORMAT'

# the DAI link resolved the way the DT asked
dmesg | grep -iE 'mcasp|tdm8|simple-card|uac2'
```

On the **host** the board enumerates as an 8-in/8-out UAC2 interface:

```sh
lsusb -v -d 1d6b:0104 | grep -E 'bNrChannels|bSubframeSize|tSamFreq|bmAttributes'
arecord -D hw:<board>,0 -c 8 -f S32_LE -r 48000 -d 5 /tmp/eight.wav
```

### Proving the wire before trusting the loop

```sh
# board -> FPGA: 8 channels of silence, just to see BCLK/FSYNC being consumed
aplay -D hw:TDM8,0 -c 8 -f S32_LE -r 48000 -d 5 /dev/zero

# FPGA -> board: capture raw and check the slots are not all zero / not rotated
arecord -D hw:TDM8,0 -c 8 -f S32_LE -r 48000 -d 2 /tmp/tdm8.wav
```

A **one-slot rotation** in the captured channels means the `dsp_a` ↔ `dsp_b`
choice is wrong. All-zero capture with a healthy `rx_packets`-equivalent means
FSYNC polarity — add `simple-audio-card,frame-inversion`.

---

## 7. Clock drift: the one thing that will bite

The FPGA's oscillator and the USB host's clock are independent.

* **host → board (USB OUT)** is handled in hardware-ish: the gadget declares `c_sync=async`, so f_uac2 exposes an explicit **feedback endpoint** and the host rate-adapts.

  The feedback value is driven by the ALSA control `Capture Pitch 1000000` on the gadget card (nominal 1 000 000):

  ```sh
  amixer -c UAC2Gadget controls | grep Pitch
  amixer -c UAC2Gadget cset name='Capture Pitch 1000000' 1000050   # +50 ppm
  ```

* **board → host (USB IN)** has no feedback endpoint — that direction of USB
  isochronous has none by design; the host simply accepts what we send.

So the residual drift lands on `alsaloop`. `TDM8_SYNC` picks how it is absorbed:

| `TDM8_SYNC`  | Behaviour |
|--------------|-----------|
| `samplerate` | **default.** Asynchronous sample-rate conversion via libsamplerate. Survives indefinitely, costs CPU. |
| `none`       | Straight copy. Lowest CPU and latency, drifts to an xrun eventually — fine for bring-up and short captures. |
| `captshift` / `playshift` | Rate-shift one side instead of resampling. |

Lower `TDM8_LATENCY_US` (default 8000 µs per direction) once it is stable; watch
for `XRUN` in `/usr/sbin/tdm8-uac2.sh status`.

---

## 8. Tunables

The MYIR board ships `br2-external/board/myir-am62x/rootfs-overlay/etc/tdm8/tdm8.env` as `/etc/tdm8/tdm8.env`. The table lists every variable that file sets.

The "MYIR value" column is the value in that tracked file. A script fallback is named in the notes when it differs.

| Variable | MYIR value | Notes |
|---|---|---|
| `TDM8_ENABLE` | `yes` | `yes` makes `S99usb_gadgets` build the TDM8 gadget + bridge at boot. Without the file, `S99usb_gadgets` falls back to `no` |
| `TDM8_DIRECTION` | `duplex` | `duplex` \| `capture` \| `playback`. McASP1 on J11 carries both directions; the other values exist for boards missing a McASP clock ([TI SK-AM62B TDM8](tdm8-sk-am62b.md)) |
| `TDM8_RATE` | `48000` | must match the FPGA's FSYNC |
| `TDM8_CHANNELS` | `8` | sets the UAC2 channel mask (`0xff`) |
| `TDM8_FORMAT` | `S32_LE` | `S32_LE`/`S24_3LE`/`S16_LE`; drives `p_ssize`/`c_ssize` (4/3/2) |
| `TDM8_CARD_ID` | `TDM8` | from `simple-audio-card,name` |
| `TDM8_GADGET_CARD_ID` | `UAC2Gadget` | f_uac2's card name with the `_` stripped by ALSA |
| `TDM8_SYNC` | `samplerate` | see §7 |
| `TDM8_LATENCY_US` | `8000` | `alsaloop -t` |
| `TDM8_WAIT_CARDS` | `20` | seconds the bridge waits for both cards at boot |
| `TDM8_REQ_NUMBER` | `4` | pre-allocated USB requests; 8 ch needs more than f_uac2's default 2 |
| `TDM8_FB_MAX` | `5` | max extra bandwidth for the async feedback endpoint |
| `TDM8_ECM` | `yes` | keep `usb0` (ssh/rauc) in the same composite gadget |
| `TDM8_USB0_IP` | empty | set a private device address/prefix, as [owner provisioning](../owner-provisioning.md#identity) says; empty leaves the network configuration unchanged |
| `TDM8_ECM_DEV_ADDR` | empty | the gadget's `usb0` MAC (ECM `dev_addr`): kernel-generated unless a private overlay supplies it |
| `TDM8_ECM_HOST_ADDR` | empty | the host-side interface's MAC (ECM `host_addr`): kernel-generated unless a private overlay supplies it |
| `TDM8_UDC` | *(empty: auto)* | first entry in `/sys/class/udc` |

`tdm8-uac2.sh` sub-commands: `up`, `down`, `status`, `gadget-up`, `gadget-down`,
`bridge-up`, `bridge-down`.

---

## 9. Troubleshooting

| Symptom | Cause |
|---|---|
| No `TDM8` card in `/proc/asound/cards` | `snd-soc-kl-tdm8-dummy` or `snd-soc-simple-card` not loaded, or the `tdm8` extlinux label was not selected (check `uname -r` = `7.1.0-tdm8` and that `/ti/k3-am625x-myd-6254-tdm8.dtb` is the booted `fdt`) |
| `TDM8` card exists, every open blocks | FPGA is not driving BCLK/FSYNC. McASP is the slave; it cannot self-start. Also check JP2 is open |
| Channels rotated by one slot | `dsp_a` vs `dsp_b` mismatch with the FPGA framing |
| Capture is all zeros | FSYNC polarity → `simple-audio-card,frame-inversion`; or AXR2 not landing on J11-17 |
| No `UAC2Gadget` card | Gadget not bound. `cat /sys/kernel/config/usb_gadget/g/UDC` should read `31000000.usb` |
| Host sees 2 channels, not 8 | An older gadget is still bound — `tdm8-uac2.sh gadget-down`, then `up`. `/root/setup_gadgets.sh` builds a different UAC2 (96 kHz, 3-byte) |
| Steady XRUN growth | clock drift — set `TDM8_SYNC=samplerate`, raise `TDM8_LATENCY_US` |
| `alsaloop: command not found` | rootfs predates `BR2_PACKAGE_ALSA_UTILS_ALSALOOP=y`; rebuild Buildroot |
| `failed to set up loop device: No such file or directory` when building an SD image | build **host** problem, not the board: the `loop` module is not loadable. Usually a kernel upgrade with no reboot — `uname -r` no longer matches any `/lib/modules/*`. Reboot the build host |

`dmesg | grep davinci-mcasp` reports the resolved BCLK/FSYNC and slot geometry;
`/proc/asound/card*/pcm*/sub*/status` (also printed by `tdm8-uac2.sh status`)
gives per-stream hw/appl pointers and XRUN counts.

---

## 10. Relationship to the AVB stack

This is a *separate* path from [AM62x AVB bring-up](../network/avb-am62x.md).

There, a UAC2 interface is plugged into a **Type-A host** port and driven by `snd-usb-audio`; here the board itself **is** the UAC2 device on the OTG port.

They can coexist — nothing here touches `eth1`, the CBS shaper or gPTP.

Once TDM8 works, its eight channels can feed PipeWire/`module-avb` instead of, or alongside, the gadget. This changes only the bridge layer, not kernel or device tree.

---

## 11. iPhone and iPad (USB profile)

`tdm8-uac2.sh` builds the same descriptors for every host unless the owner
selects a USB profile.

On the USB-to-Milan bridge the setting goes in
`/data/etc/avb/local.env`, which `uac2-milan.env` reads last. It takes effect
at the next boot (or the next `gadget-up`):

```sh
TDM8_USB_PROFILE=ios
```

An iPhone 17 (USB-C) powers the board, accepts the configuration and offers its
32 board-to-host channels as an input, but offered no output. The `ios` profile
changes only the host-to-board side:

| Variable | Default | `ios` | Effect |
|---|---|---|---|
| `TDM8_OUT_CHMASK` | *(empty)* | `0x3` | the first host-to-board channels get spatial locations (front left/right); channels 3-32 keep none. `bmChannelConfig` of the USB streaming input terminal and the OUT AS header |
| `TDM8_CLK_SET_CUR` | `no` | `yes` | f_uac2 accepts a host's SET_CUR of the fixed 48 kHz clock instead of stalling it (upstream f_uac2 always accepted it) |

Both need `res/tdm8-pb2/uac2-patches/0009`; on a kernel without it the script
warns and builds the default descriptors. An owner setting wins over the
profile (`TDM8_OUT_CHMASK=` in `local.env` turns the mask off again).

With the profile, host-to-board channels 1 and 2 are named by their location
(front left, front right).

Channels 3-32 keep their names, "AVB Out 03" to
"AVB Out 32" ([usb-names.md](../usb-names.md)): f_uac2 takes names only for
the channels without a location.

The profile has no USB loopback: it stays 32 × 32 (`TDM8_LOOPBACK_CHANNELS`
defaults to 0 under it, 2 otherwise).

The iPhone was validated with 32 board-to-host channels, and the profile exists
to keep the descriptors an iPhone accepts. 34 channels have not been run against
an iPhone or iPad.

To try them, set `TDM8_LOOPBACK_CHANNELS=2` beside the profile in `local.env`.

The default profile has the loopback: board-to-host channels 33 and 34,
"Loopback 01" and "Loopback 02", carry back what the host plays on its channels
1 and 2 ([usb-names.md](../usb-names.md#the-usb-loopback)).

A packet of 7 frames of 34 channels is 952 bytes, inside the 1024 of one
high-speed isochronous transaction.

The kernel patches already in `res/tdm8-pb2/uac2-patches` carry it: explicit
channel counts (0004, 0005, up to 255 channels), 34 channel names (0008), the
bandwidth in 32 bits (0003).

Bisection knobs, valid with or without a profile:

| Variable | Default | Values |
|---|---|---|
| `TDM8_OUT_SYNC` | `async` | `adaptive` drops the explicit feedback endpoint: the host's clock leads, so the media plane drifts against Milan; for diagnosis only |
| `TDM8_OUT_TERMINAL_TYPE` | *(f_uac2: Speaker `0x0301`)* | e.g. `0x0302` Headphones, `0x0603` Line connector |
| `TDM8_MAX_POWER_MA` | `250` | `bMaxPower` in mA (at most 500) |
| `TDM8_SELF_POWERED` | `no` | `yes` sets the self-powered bit, for a board with its own supply |

Apart from the stream, terminal and channel names ([usb-names.md](../usb-names.md)),
the default profile's descriptors are those of v4.0.1.

The `ios` profile
has not yet been run against Windows, Linux or macOS hosts.
