# How to configure the SD

Historical guide: versions, deployment state, and validation claims below describe the original setup. Recheck them against your checkout and hardware before use.

Run repository commands from the repository root. Replace [uppercase placeholders](../README.md#placeholders) with your own configuration; recorded observations are not new validation.

fdisk /dev/sdx

First partition:

* make first partition at least 256M big
* make it bootable
* and type as FAT 32 (LBA) 0xc

Second partition ( ext4 )

* make second partition as big as needed
* make it Linux  0x83

write it


format it:

* First partition (boot): **`mkfs.vfat -F 32 -a -n BOOT /dev/sdxN`** (the `-a` is the fix), or **`mformat -R 6 -F -v BOOT -i /dev/sdxN ::`** (mtools).

  CRITICAL — known **dosfstools 4.2 boot-ROM regression** (dosfstools#165, Bootlin): mkfs.fat ≥4.2 *aligns* the filesystem, shrinking the **total-sector count at offset 0x20** (e.g. 614400→614376).

  TI AM335x and K3/AM62x boot ROMs need the full count. Plain `mkfs.vfat -F 32` produces the recorded non-bootable layout.

  Power-on hangs silently, without serial output or heartbeat. U-Boot still reads it, allowing DFU/external boot.

  `-a` disables alignment (restores 614400); `mformat`/old `mkdosfs` also write the full count.

  Reference (verified): dosfstools issue #165 <https://github.com/dosfstools/dosfstools/issues/165> (root cause: 4.1=0xC0000 vs 4.2=0xBFFEC, ROM needs the full count) and the `-a` workaround at Bootlin <https://bootlin.com/blog/workaround-for-creating-bootable-fat-partition-for-beagle-bone-am335x-on-recent-distros/>.
* Second partition with mkfs.ext4 -L rootfs -o^64 for beyond 2038 limit


Then in the boot partition copy:

* r5/tiboot3.bin
* a53/tispl.bin
* a53/u-boot.img
