# TDM8 → USB Audio Class 2.0 gadget on the TI SK-AM62B-P1

This provides the MYIR TDM8/UAC2 function on SK-AM62B-P1; see `README.tdm8-uac2.md`.

AM62x exposes the AVB FPGA’s TDM8 link as multichannel UAC2 over USB-C, allowing render and capture validation.

```
  FPGA  ──8 slots──▶ McASP AXR rx ──▶ hw:TDM8 capture  ──alsaloop──▶ gadget playback ──USB IN ──▶ host
  FPGA  ◀─8 slots─── McASP AXR tx ◀── hw:TDM8 playback ◀─alsaloop─── gadget capture  ◀─USB OUT─── host
        ◀─BCLK 12.288 MHz ── FSYNC 48 kHz ──  (FPGA is bit-clock and frame master)
```

Everything above the device tree ;  the codec shim, the kernel fragment, the gadget builder, the `alsaloop` bridge, `/etc/tdm8/tdm8.env` ;  is shared with the MYIR board.

Read `README.tdm8-uac2.md` first: this file only documents what is different, and §2, §7 and §10 there apply verbatim.

---

## 1. The connector problem on this board, and the two answers

On the MYIR MYD-YM62X, McASP1's four TDM wires come out on the J11 GPMC header
and nothing else wants them. The SK-AM62B-P1 is not so kind.

### McASP1 ;  the right McASP, the wrong connector

TI's own `main_mcasp1_pins_default` in `k3-am62x-sk-common.dtsi` muxes **exactly
the four pads the MYIR TDM8 link uses, in the same directions**:

| Signal | Pad | Mux | Ball | SoC dir |
|---|---|---|---|---|
| `MCASP1_ACLKX` ;  BCLK | `0x0090` | 2 | M24 | **in** |
| `MCASP1_AFSX` ;  FSYNC | `0x0098` | 2 | U23 | **in** |
| `MCASP1_AXR0` ;  SoC→FPGA | `0x008c` | 2 | L25 | **out** |
| `MCASP1_AXR2` ;  FPGA→SoC | `0x0084` | 2 | L23 | **in** |

so the device-tree delta is a near-copy of the MYIR one.

But on the SK those four nets are the **on-board audio bus**.

A FET switch and buffer connect these signals to three loads: TLV320AIC3106 at the TRRS jack, SII9022 HDMI I²S, and M.2 E-key BT PCM.

Mainline names the three control lines on the TCA6424 expander (`exp1`, `0x22` on `main_i2c1`):

```
line 18  MCASP1_FET_EN
line 19  MCASP1_BUF_BT_EN
line 20  MCASP1_FET_SEL
```

Of the four, only **`MCASP1_AXR2` reaches J3 (pin 15)** and `MCASP1_AXR1` reaches J3-31.

ACLKX, AFSX and AXR0 reach no header. Connect at the M.2 E-key BT PCM pins behind MCASP1_BUF_BT_EN, or at the buffer.

### McASP0 ;  the right connector, one pin short

The 40-pin user expansion header **J3** (RPi-compatible; `SPRUJ40` Table 2-25)
carries most of McASP0:

| J3 pin | Net name | Ball | Pad | McASP0 function (mux 0) |
|---|---|---|---|---|
| 11 | `EXP_SPI2_CS1` | B20 | `0x01a4` | `MCASP0_ACLKX` |
| 12 | `EXP_SPI2_CS0` | E19 | `0x01ac` | `MCASP0_AFSR` |
| 33 | `EXP_EHRPWM1_B` | E18 | `0x01a0` | `MCASP0_AXR0` |
| 35 | ;  | A19 | `0x0198` | `MCASP0_AXR2` |
| 36 | `EXP_EHRPWM1_A` | B18 | `0x019c` | `MCASP0_AXR1` |
| 38 | ;  | B19 | `0x0194` | `MCASP0_AXR3` |
| 39 | ;  | A20 | `0x01b0` | `MCASP0_ACLKR` |

**`MCASP0_AFSX` (pad `0x01a8`, ball D20) is not on J3.** That single omission is
what splits this board in two, because of how the McASP is wired internally:

* the **transmit** section is clocked by `ACLKX` + `AFSX` ;  always, in both
  synchronous and `ti,async-mode`;
* the **receive** section uses `ACLKX`/`AFSX` when `ASYNC = 0`, or `ACLKR`/`AFSR`
  when `ASYNC = 1`.

There is no register path that feeds the transmit section from `ACLKR`/`AFSR` (see `davinci_mcasp_hw_params()` → `mcasp_common_hw_param()` in `sound/soc/ti/davinci-mcasp.c`).

So on J3 the FPGA can drive a receive frame and nothing else: **capture only**, whichever side is master.

### So: two device trees, pick one at the boot menu

| | `k3-am625-sk-tdm8.dtb` | `k3-am625-sk-tdm8-j3.dtb` |
|---|---|---|
| McASP | **McASP1** | **McASP0** |
| Directions | 8 in **and** 8 out | 8 in only |
| `TDM8_DIRECTION` | `duplex` | `capture` |
| UAC2 interface | 8-in / 8-out | 8-in / 0-out |
| Where the cable goes | M.2 E-key BT PCM pins / the audio buffer | J3, a plain ribbon |
| On-board `AM62x-SKEVM` card | disabled (McASP1 is ours) | still there |
| Gotcha | the TCA6424 FET lines have to isolate the codec | J3-39/J3-12 are the TIFS trace UART |

`build-tdm8-uac2-sk.sh stage` puts both on the card plus `notdm8` (the same
kernel on the stock SK device tree), with `tdm8` as the default and
`prompt 1 / timeout 30`, so the serial console always has a way out.

### Wiring ;  McASP1 variant (8×8)

Four wires plus ground, same contract as the MYIR link:

| Wire | SoC signal | FPGA side | Direction |
|------|------------|-----------|-----------|
| 1 | `MCASP1_ACLKX` | bit clock out, 12.288 MHz | FPGA → SoC |
| 2 | `MCASP1_AFSX` | frame sync out, 48 kHz | FPGA → SoC |
| 3 | `MCASP1_AXR2` | serial data out, 8 slots | FPGA → SoC |
| 4 | `MCASP1_AXR0` | serial data in, 8 slots | SoC → FPGA |
| 5,6 | `GND` | ground | ;  |

#### Pin-to-pin: full duplex, SK-AM62B-P1 to AX7101 J11

There is NO clean J3-to-J11 ribbon for full duplex.

Only McASP1 AXR2 reaches J3, at pin 15. ACLKX, AFSX and AXR0 require the M.2 BT PCM connection behind MCASP1_BUF_BT_EN, or the audio buffer.

| Function | AX7101 J11 pin (ball) | Direction | SoC signal (ball) | SK access point |
|---|---|---|---|---|
| Data out, 8 slots (render) | **5** (A20) | FPGA -> SoC | `MCASP1_AXR2` (L23) | **J3-15** (on the header) |
| BCLK 12.288 MHz | **6** (B20) | FPGA -> SoC | `MCASP1_ACLKX` (M24) | M.2 E-key / buffer (no header) |
| FSYNC 48 kHz | **8** (F19) | FPGA -> SoC | `MCASP1_AFSX` (U23) | M.2 E-key / buffer (no header) |
| Data in, 8 slots (capture) | **7** (F20) | SoC -> FPGA | `MCASP1_AXR0` (L25) | M.2 E-key / buffer (no header) |
| GND | **1**, **37**/**38** | shared | `GND` | J3 ground (for AXR2) + M.2/buffer ground |

Before connecting, isolate the codec, HDMI and BT loads through TCA6424 lines MCASP1_FET_EN, MCASP1_BUF_BT_EN and MCASP1_FET_SEL.

The device tree hogs their experimentally confirmed levels. Otherwise, FPGA and codec outputs can contend.

Same 3.3 V, same 22-33 ohm series resistor in BCLK, same <= 15 cm ribbon rule.

Exact M.2 and buffer pins for ACLKX/AFSX/AXR0 require the SK-AM62B-P1 schematic, TI SPRUJ40 or the EVM schematic. It was unavailable during bring-up.

Until verified, use header-only McASP0 capture on J3: one ribbon, eight inputs.

Full duplex needs the schematic or scoped buffer nets before connecting its three off-header wires.

### Wiring - split full duplex (capture AND render), the recommended 8x8

The split tree, `k3-am625-sk-tdm8-split.dtb`, uses one McASP transmitter and one receiver. The FPGA’s BCLK and FSYNC each fan out to both.

McASP1 transmits (feeds the FPGA capture), McASP0 receives in async mode (captures the FPGA render).

This is better than the single-McASP McASP1 tree because only the transmit CLOCK pair has to leave the header; every data wire is on J3.

Two off-header wires instead of three, and no bus-isolation FET juggling.

| Function | AX7101 J11 pin (ball) | Direction | SK signal (ball, pad) | SK access point |
|---|---|---|---|---|
| BCLK 12.288 MHz | **6** (B20) | FPGA -> SoC | MCASP0_ACLKR (A20, 0x1b0) **and** MCASP1_ACLKX (H25, 0x024) | **J3-39** and **OSPI0_D6 (solder)** |
| FSYNC 48 kHz | **8** (F19) | FPGA -> SoC | MCASP0_AFSR (E19, 0x1ac) **and** MCASP1_AFSX (J22, 0x028) | **J3-12** and **OSPI0_D7 (solder)** |
| Data out, render (8 slots) | **5** (A20) | FPGA -> SoC | MCASP0_AXR0 (E18, 0x1a0), SoC RX | **J3-33** |
| Data in, capture (8 slots) | **7** (F20) | SoC -> FPGA | MCASP1_AXR1 (L24, 0x088), SoC TX | **J3-31** |
| GND | **1**, **37**/**38** | shared | GND | J3-25/34 (and a ground beside the OSPI solder pads) |

Each FPGA clock drives two 3.3 V CMOS loads. Place its 22-33 ohm series resistor before the split, at the FPGA, and keep both stubs short.

BCLK from J11.6 goes to J3-39 and to the OSPI0_D6 pad; FSYNC from J11.8 goes to J3-12 and to the OSPI0_D7 pad.

Only those two clock wires (OSPI0_D6/D7, balls H25/J22) are off-header solder points; the two data wires and both grounds are on J3.

While booted, this tree disables:

- OSPI NOR, whose D6/D7 pads carry transmit clocks.
- MAIN_UART1 on J3-39/J3-12, the TIFS trace UART; scope J3-39 first.
- EHRPWM1 on J3-33.
- The 3.5 mm codec, `codec_audio`, because McASP1 belongs to this link.

It registers TWO ALSA cards, TDM8TX and TDM8RX.

To run it: build with `BOARD=sk ./build-tdm8-uac2-sk.sh all`, select the `tdm8-split` label at the boot menu (or set `TDM8_DEFAULT_LABEL=tdm8-split`), and in `/etc/tdm8/tdm8.env` set `TDM8_DIRECTION=duplex` and uncomment `TDM8_CARD_ID_TX=TDM8TX` and `TDM8_CARD_ID_RX=TDM8RX`.

The bridge then pumps the host's USB-OUT into TDM8TX (McASP1 -> FPGA capture) and TDM8RX (McASP0 <- FPGA render) into the host's USB-IN, an 8-in / 8-out UAC2 device on the USB-C port.

McASP transmit requires its own ACLKX/AFSX pins. Neither transmit frame-sync ball reaches an expansion header: MCASP0_AFSX is D20; MCASP1_AFSX is J22.

Splitting cannot remove that restriction. McASP1 transmits through AXR1 on J3-31; asynchronous McASP0 receives through J3 ACLKR/AFSR.

Only the transmit-clock pair then needs off-header connections.

Before connecting, take the on-board loads off the bus, or the codec and the FPGA will drive into each other.

The expander lines are named, so find them rather than counting:

```sh
gpiofind MCASP1_FET_EN MCASP1_BUF_BT_EN MCASP1_FET_SEL
# e.g. gpiochip2 18 / gpiochip2 19 / gpiochip2 20

# read the as-booted state first, then try the other one and re-check with a scope
gpioget $(gpiofind MCASP1_FET_EN)
gpioset $(gpiofind MCASP1_FET_EN)=0
```

The device tree does not define these three polarities, so the BSP leaves them unspecified.

After validating levels, uncomment the gpio-hog block in `res/tdm8-sk/k3-am625-sk-tdm8.dts` to preserve the configuration across reboot.

### Wiring ;  McASP0 / J3 variant (8 in)

| Wire | J3 pin | SoC signal | FPGA side |
|------|--------|------------|-----------|
| 1 | **39** | `MCASP0_ACLKR` | bit clock out, 12.288 MHz |
| 2 | **12** | `MCASP0_AFSR` | frame sync out, 48 kHz |
| 3 | **33** | `MCASP0_AXR0` | serial data out, 8 slots |
| 4 | 6, 9, 14, 20, 25, 30, 34 | `GND` | ground |

#### Pin-to-pin: SK-AM62B-P1 J3 to AX7101 J11

The FPGA TDM wires come out on the AX7101's 40-pin "FPGA 40 PIN External IO"
header **J11** (`sw/litex/platforms/alinx_ax7101.py`, the `tdm` resource). For
the capture-only J3 path connect exactly these, ground included:

| Function | AX7101 J11 pin (ball) | Direction | SK-AM62B J3 pin (signal) |
|---|---|---|---|
| BCLK 12.288 MHz | **6** (B20) | FPGA -> SoC | **39** (`MCASP0_ACLKR`) |
| FSYNC 48 kHz | **8** (F19) | FPGA -> SoC | **12** (`MCASP0_AFSR`) |
| Data, 8 slots (render) | **5** (A20) | FPGA -> SoC | **33** (`MCASP0_AXR0`) |
| GND | **1** | shared | **34** (or 6/9/14/20/25/30) |
| GND | **37** (or 38) | shared | **25** (or another J3 ground) |

Five conductors, three signals and two grounds. Rules:

- **No power rail between the boards.** AX7101 J11.2 is +5 V and J11.39/J11.40 are +3.3 V; SK J3-1/17 are `VCC3V3_EXP` and J3-2/4 are `VCC5V0_EXP`.

  Leave all of them unconnected; the SK powers from its own USB-C.
- Both ends are 3.3 V I/O (AX7101 banks 15/16 at 3.3 V; the SK J3 bank is 3.3 V),
  so no level shifter.
- Put a 22-33 ohm series resistor in the BCLK wire (J11.6 -> J3-39), and scope
  J3-39 for TIFS trace-UART traffic before plugging in.
- Ribbon <= 15 cm; pair each signal with an adjacent ground at both ends.
- Continuity-check that AX7101 J11 pins 1, 37 and 38 are ground (the vendor
  schematic draws them with a ground symbol but does not number the rail).

The FPGA's capture-in pin (`din`, J11.7, ball F20, SoC -> FPGA) and `mclk`
(J11.3) are **not used** on the J3 capture-only path; they belong to the McASP1
duplex variant above.

Two on-board owners are released by `k3-am625-sk-tdm8-j3.dts`:

* **`&epwm1` → disabled.** `EHRPWM1_B` is the same pad as `MCASP0_AXR0`.
* **`&main_uart1` → disabled.** J3-39 and J3-12 are `UART1_TXD`/`UART1_RXD`, and mainline marks that node `status = "reserved"` with the comment *"Main UART1 is used by TIFS firmware"*.

Disabling the node prevents Linux from claiming the pads. It cannot stop TIFS firmware trace output.

If enabled, that trace still drives J3-39 against the FPGA BCLK.

  Scope J3-39 for UART traffic before you plug the cable in, and put a 22–33 Ω series resistor in the BCLK wire either way.

J3 uses 3.3 V signaling. Expander controls EXP_PS_3V3_En and EXP_PS_5V0_En switch VCC3V3_EXP at J3-1/17 and VCC5V0_EXP at J3-2/4.

Leave J3-27/28 I2C0 alone; the HAT ID EEPROM uses it.

Keep the ribbon ≤ 15 cm and use the ground pins next to the signals, not only the ends.

### USB side

The gadget binds **usb0** (`31000000.usb`), the DRD behind the **USB-C port**, which on this board is also the power inlet.

Both TDM8 device trees set `dr_mode = "peripheral"` so the gadget binds deterministically; PD is negotiated by the TPS6598x independently, so the board still powers up normally.

Drop that override to go back to mainline's role switching.

There is no USB3 PHY: the gadget runs USB 2.0 high-speed, and 8 ch × 4 B × 48 kHz = 192 B per 125 µs microframe against 1024 B available.

Sources for the pin tables: `SPRUJ40` *EVM User's Guide: SK-AM62, SK-AM62B,
SK-AM62B-P1* Table 2-25, cross-checked against the `P11/P26/P33/P36 of J3`
comments and `main_mcasp1_pins_default` in mainline `k3-am62x-sk-common.dtsi`,
and against `doc/board/ti/am62x_sk.rst` in U-Boot.

---

## 2. Clock and framing contract

Identical to the MYIR link ;  see `README.tdm8-uac2.md` §2.

The FPGA owns the oscillator and masters bit clock and frame sync. BCLK is 48000 × 8 × 32 = 12.288 MHz; FSYNC is 48 kHz.

The format is dsp_a, eight 32-bit slots, with 24 valid bits left-justified in S32_LE.

`TDM8_RATE` only tells software what to expect; nothing on the AM62x side can force a rate onto a link it does not clock.

The McASP1 tree runs **synchronous** (no `ti,async-mode`) because `MCASP1_ACLKR`
/`AFSR` are not wired. The J3 tree runs **asynchronous**, which is the whole
reason it can receive at all.

---

## 3. What this adds to the BSP

| File | Role |
|---|---|
| `res/tdm8-sk/k3-am625-sk-tdm8.dts` | McASP1 8×8 device tree. `#include`s mainline `k3-am625-sk.dts`. |
| `res/tdm8-sk/k3-am625-sk-tdm8-j3.dts` | McASP0-on-J3 capture-only device tree. |
| `res/tdm8-sk/apply-tdm8-sk-dts.sh` | Idempotently copies both into `linux/arch/arm64/boot/dts/ti/` and registers them in that `Makefile`. |
| `build-tdm8-uac2-sk.sh` | The kernel steps are `build-tdm8-uac2-pb2.sh`'s; `stage`, `deploy` and the A/B `card`. |
| `br2-external/board/common/rootfs-overlay/` | The board-independent half of the rootfs overlay, **moved out of `board/myir-am62x/`**: `usr/sbin/tdm8-uac2.sh`, `etc/init.d/S99usb_gadgets`, `root/setup_gadgets.sh`, `root/remove_usb.sh`. Both boards' defconfigs now list two overlay dirs. |
| `br2-external/board/ti-sk-am62b/` | `post-build.sh`, run by `bb_pocketbeagle2_avb_defconfig`: the SK's board files under `/usr/share/board/sk-am62b/`, from `board-data/` and the PocketBeagle 2's. |
| `build.sh` | `SK` target: the PocketBeagle 2's U-Boot, TF-A, OP-TEE and TI firmware commits with `am62x_evm_{r5,a53}_defconfig` -> `u-boot-pb/out_sk/`. |
| `build-spare-sd.sh` | Gained `BOOTSRC` / `UBOUT` / `R5_NAME` / `R5` / `TISPL` / `UB` overrides. MYIR defaults unchanged. |

Shared with the MYIR board: `res/tdm8/kl-tdm8-dummy.c`,
`res/tdm8/apply-tdm8-kernel.sh`, `res/tdm8/patches/`, `res/kl-tdm8-uac2.config`.

### The BCDMA cyclic-RX kernel patch

`res/tdm8/patches/0001-dmaengine-ti-k3-udma-count-bcdma-cyclic-rx-static-tr-z-in-bursts.patch` is a fix in `drivers/dma/ti/k3-udma.c`, and it applies to this board for the same reason it applies to the other two: the SoC, not the wiring.

Without it an 8-channel capture dies after exactly one period with `read error: Input/output error`, whatever the period size.

On a BCDMA `DEV_TO_MEM` cyclic channel the upstream driver programs the PDMA static TR Z (`BSTCNT`) in elements, but the PDMA counts it in bursts of `elcnt` elements.

The two agree only while `elcnt` is 1.

`rx-num-evt = <32>` requests 32-word McASP bursts. The PDMA closes a packet every 32 periods, but every period’s last TR carries EOP.

That mismatch retires the cyclic descriptor after one period.

The patch counts each period’s Z value in bursts, matching packet mode. It retains EOP on every RX period so BCDMA RX teardown can complete.

The first version of this fix (kernel build `#5`, 2026-09-17) took EOP off RX instead.

Capture ran, but every capture stop then timed out in `udma_synchronize()` (`chan<N> teardown timeout!`) and fell back to the hard channel reset.

The alsaloop bridge restarts capture on every xrun, and on the PocketBeagle 2 that left CPU 0 in an interrupt livelock (RCU stall) seconds after the bridge started.

This version (build `#6`, 2026-09-28) ran the bridge for 30 minutes with one teardown completion per capture stop and no stall.

`res/tdm8/apply-tdm8-kernel.sh` stages it with the codec shim, so the `shim` phase of `build-tdm8-uac2-sk.sh` applies it and every kernel-building phase runs `shim` first.

It is not a manual step, and nothing is committed into the `linux` submodule.

Proof on the board:

```sh
arecord -D hw:TDM8,0 -c8 -f S32_LE -r48000 -d3 /tmp/c.wav
ls -l /tmp/c.wav        # exit 0 and exactly 4608044 bytes
```

**No stop-time residue.** With this version a capture stop completes its teardown.

A `chan<N> teardown timeout!` at stop, or an RCU stall on CPU 0 soon after the bridge starts, means the kernel still carries the build `#5` workaround: rebuild from the current `res/tdm8/patches/` and redeploy.

`README.tdm8-pb2.md` section 3 has the full write-up.

### No device-tree injector here

The MYIR board boots a vendor blob with no source and no `__symbols__`, which is why `res/tdm8/mk-tdm8-dtb.py` exists.

Mainline carries `k3-am625-sk.dts`, so the SK trees are ordinary sources that `#include` it and are built by `dtc` in the normal way.

Verify the delta at any time:

```sh
./build-tdm8-uac2-sk.sh dtb
diff <(dtc -q -I dtb -O dts res/tdm8-sk/k3-am625-sk.dtb) \
     <(dtc -q -I dtb -O dts res/tdm8-sk/k3-am625-sk-tdm8.dtb)
```

For the McASP1 tree that is: the model string, `dr_mode`, `tdm-slots 2 → 8`, `tx/rx-num-evt`, `status = "disabled"` on `codec_audio`, and the two new root nodes.

`serial-dir` and the pinmux need no change at all ;  TI already has `1 0 2 0` and the four pads.

### One kernel tree, two boards

`build-tdm8-uac2.sh` (MYIR) and `build-tdm8-uac2-sk.sh` (SK) share `./linux` and each rewrites `linux/.config` in its `config` step.

Run one board's `image` or `all` through to the end before starting the other's; switching boards means a full reconfigure and rebuild either way.

There is one kernel, the PocketBeagle 2's, built by `build-tdm8-uac2-pb2.sh` with the SK's trees beside its own.

---

## 4. Build and deploy to a live board

```sh
# one shot: clone v7.1, add the shim + device trees, config, build, deploy
BOARD=sk ./build-tdm8-uac2-sk.sh all

# or step by step
./build-tdm8-uac2-sk.sh shim     # kl-tdm8-dummy.c into linux/ + Kconfig/Makefile,
                                 # and res/tdm8/patches/*.patch into the tree
./build-tdm8-uac2-sk.sh dts      # both SK .dts into linux/ + ti/Makefile
./build-tdm8-uac2-sk.sh config   # arm64 defconfig + the two fragments
./build-tdm8-uac2-sk.sh dtb      # tdm8, tdm8-j3 and stock SK dtbs -> res/tdm8-sk/
./build-tdm8-uac2-sk.sh build    # build-tdm8-uac2-pb2.sh build: Image.gz + modules -> .kstage-tdm8-pb2/
./build-tdm8-uac2-sk.sh deploy   # scp + a new extlinux menu, originals kept
```

Env: `KVER` (default `v7.1`), `BOARD` (ssh alias, default `sk`), `JOBS`,
`CROSS_COMPILE` (default `aarch64-linux-gnu-`).

`config` pulls `/proc/config.gz` from `$BOARD` if it answers and otherwise starts from plain `arm64 defconfig`, which already carries the whole K3 base.

It then asserts that `SND_SOC_KL_TDM8_DUMMY`, `SND_SIMPLE_CARD`, `SND_SOC_DAVINCI_MCASP`, `USB_F_UAC2`, `USB_CONFIGFS` and `USB_DWC3_AM62` survived `olddefconfig`, and separately that `MMC_SDHCI_AM654`, `GPIO_PCA953X` and `REGULATOR_GPIO` are `=y` ; the microSD's `vmmc` regulator hangs off the TCA6424 expander, so as modules the board cannot reach its own rootfs.

`deploy` writes a **new** `extlinux.conf` with `tdm8`, `tdm8-j3` and `notdm8` and
keeps the original as `extlinux.conf.orig`.

This path leaves the rootfs alone. For `alsaloop`, `amixer`, `libsamplerate` and
`gpioset`, build the rootfs as in §5.

---

## 5. Build it into the image

The SK runs the PocketBeagle 2's software: the same kernel, root file system and RAUC bundle, on an A/B card of the PocketBeagle 2's layout. See [One software stack](docs/integrator/porting-sk-am62b.md#one-software-stack).

Only the device trees, the loaders' board configuration and the files picked at boot are the SK's own ([board detection](docs/integrator/porting-sk-am62b.md#board-detection)).

### The commands, in order

From the BSP root:

```sh
# 0. host prerequisites: README.prereq.md
./fetch.sh                                   # 1. sources, and loaders-src/ at res/uboot/loaders.pin
./build.sh SK                                # 2. the SK's loaders -> u-boot-pb/out_sk
BOARD=none ./build-tdm8-uac2-sk.sh card      # 3. kernel, rootfs, bundle, factory card
sudo dd if=res/sdcard-sk/sdcard-sk-am62b-p1-<version>.img of=/dev/sdX \
     bs=4M conv=fsync status=progress        # 4. flash
```

Step 3 builds the one kernel with `build-tdm8-uac2-pb2.sh`, so its release is `7.1.0-tdm8-pb2-rt`. Buildroot builds `bb_pocketbeagle2_avb_defconfig` into `../buildroot-pb2`.

It writes the shared bundle `bosphorus-<version>.raucb` and the SK's card `sdcard-sk-am62b-p1-<version>.img` to `res/sdcard-sk/`. A PocketBeagle 2 installs the same bundle.

### Loaders

`./build.sh SK` builds U-Boot, TF-A, OP-TEE and the TI firmware at the PocketBeagle 2's commits, with `am62x_evm_{r5,a53}_defconfig`.

The card takes the `hs-fs` `tiboot3`: SK-AM62B-P1 ships HS-FS silicon. Confirm with the banner line `SoC:   AM62X SR1.0 HS-FS`. See [silicon variants](docs/boards/silicon.md).

binman signs the loaders, so a rebuild is never byte-identical. The card takes only the three that `res/sdcard/sk-loaders.sha256` lists.

### Which device tree boots

The bootchooser loads `/boot/${sk_dtb}` from the slot, `k3-am625-sk-usb.dtb` (the bridge) by default. Every SK tree is in the slot.

For a TDM8 tree: `fw_setenv sk_dtb k3-am625-sk-tdm8.dtb`, then reboot.

### TDM8 bring-up card

`./build-tdm8-uac2-sk.sh image` still stages a single-slot extlinux card in `res/spare-sd-sk/boot` with one label per tree, for TDM8 work only.

---

## 6. Bring-up

```sh
uname -r                                   # 7.1.0-tdm8-pb2-rt
cat /proc/device-tree/model                # ... + Kebag-Logic TDM8 ...

# start the FPGA clocking BCLK/FSYNC FIRST - McASP is the slave and will not
# advance a single frame without them
/etc/init.d/S99usb_gadgets start
/usr/sbin/tdm8-uac2.sh status
```

What "good" looks like on the **McASP1** tree:

```sh
cat /proc/asound/cards
#  0 [TDM8       ]: simple-card - TDM8
#  1 [UAC2Gadget ]: UAC2_Gadget - UAC2_Gadget

aplay   -D hw:TDM8,0 --dump-hw-params /dev/zero  2>&1 | grep -E 'CHANNELS|RATE|FORMAT'
arecord -D hw:TDM8,0 --dump-hw-params -d1 /dev/null 2>&1 | grep -E 'CHANNELS|RATE|FORMAT'
dmesg | grep -iE 'mcasp|tdm8|simple-card|uac2'
```

On the **J3** tree the stock card is still registered, so expect `0 [AM62x-SKEVM]`, `1 [TDM8]`, `2 [UAC2Gadget]` ;  which is why `/etc/tdm8/tdm8.env` looks cards up by **id**, not index.

`aplay -D hw:TDM8,0` is expected to fail there: that device tree has no TX serializer.

Proving the wire, and the host side, are exactly as in `README.tdm8-uac2.md` §6:

```sh
arecord -D hw:TDM8,0 -c 8 -f S32_LE -r 48000 -d 2 /tmp/tdm8.wav
lsusb -v -d 1d6b:0104 | grep -E 'bNrChannels|bSubframeSize|tSamFreq|bmAttributes'
```

A one-slot rotation in the captured channels means `dsp_a` ↔ `dsp_b`; an all-zero
capture with healthy framing means FSYNC polarity (`simple-audio-card,frame-inversion`).

---

## 7. Tunables

`/etc/tdm8/tdm8.env` is the MYIR table (`README.tdm8-uac2.md` §8) plus one entry,
and the SK ships `TDM8_ENABLE=yes`:

| Variable | SK default | Notes |
|---|---|---|
| `TDM8_ENABLE` | `yes` | `S99usb_gadgets` builds the TDM8 gadget + bridge at boot |
| `TDM8_DIRECTION` | `duplex` | `duplex` \| `capture` \| `playback`. `capture` = the J3 device tree: UAC2 becomes 8-in / 0-out and only the `to-host` alsaloop leg runs |
| `TDM8_USB0_IP` | empty | set a private device address/prefix; empty leaves network configuration unchanged |
| `TDM8_ECM_DEV_ADDR` | empty | kernel-generated unless a private overlay supplies the device MAC |

---

## 8. Troubleshooting

Everything in `README.tdm8-uac2.md` §9 applies. Board-specific additions:

| Symptom | Cause |
|---|---|
| No `TDM8` card, `AM62x-SKEVM` present | the `notdm8` label was selected, or you are on the McASP1 tree and `codec_audio` won the race ;  check `cat /proc/device-tree/model` and the booted `fdt` |
| `TDM8` card exists, every open blocks | FPGA not driving BCLK/FSYNC ;  or, on the McASP1 tree, the FET switch still has the codec on the bus. `gpioget $(gpiofind MCASP1_FET_EN)` |
| Capture is all zeros on the McASP1 tree | the FET is routing McASP1 to the codec or HDMI bridge instead of your cable |
| J3 tree: BCLK looks like UART framing | the TIFS firmware is driving J3-39 (`UART1_TXD`). Scope it; disabling `&main_uart1` only stops Linux |
| J3 tree: `aplay` fails with `Invalid argument` | expected ;  no TX serializer. Set `TDM8_DIRECTION=capture` |
| Host sees 8-in / 8-out on the J3 tree | `TDM8_DIRECTION` is still `duplex`; the OUT endpoint has nowhere to go |
| No `UAC2Gadget` card | `cat /sys/kernel/config/usb_gadget/g/UDC` should read `31000000.usb`. If `/sys/class/udc` is empty, the Type-C port is not in device role ;  check `dr_mode = "peripheral"` made it into the booted tree |
| Board does not reach its rootfs | `GPIO_PCA953X`/`REGULATOR_GPIO`/`MMC_SDHCI_AM654` must be `=y`; the microSD's `vmmc` is gated by the TCA6424 expander |
| Boots the stock TI image instead | boot-mode switches, or U-Boot found `/boot/extlinux/extlinux.conf` on another partition first |

---

## 9. Relationship to the MYIR board

The two are independent targets in one tree: separate bootloader output dirs (`out_myir` / `out_sk`), separate Buildroot defconfigs, separate kernel releases, separate staged boot dirs and images.

They share the `linux/` submodule, the codec shim, the TDM8 kernel fragment and the whole userspace bridge, so a fix to `tdm8-uac2.sh` or `kl-tdm8-dummy.c` lands on both.

Run the same FPGA image with both devices. The MYIR results are in `README.tdm8-validation.md`; SK provides an independent McASP receiver for separating FPGA and board faults.
