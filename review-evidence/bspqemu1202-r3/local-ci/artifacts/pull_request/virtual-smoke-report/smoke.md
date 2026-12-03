# Virtual smoke set: pocketbeagle2-ethcap-2026.10.07-r2.img.xz

Input sha256 `09b268fbc71c09e9afb0b4cf233531dc33219b9c954937a416c1162316d13882`, kernel boot partition /Image-7.1.0-tdm8-pb2.gz, release `7.1.0-tdm8-pb2`.

| check | verdict | detail |
|---|---|---|
| guest | PASS | 7.1.0-tdm8-pb2 (non-RT), 4 CPUs, eth0 and usb0 |
| configfs-gadget | PASS | ecm.usb0 + uac2.0 linked, the kernel refused the absent UDC, torn down |
| adp-discovery | SKIP | the image has no AVDECC entity daemon (milan-ctrld) |
| aecp-descriptors | SKIP | the image has no AVDECC entity daemon (milan-ctrld) |
| identify | SKIP | the image has no AVDECC entity daemon (milan-ctrld) |
| relay-untag | SKIP | the image has no USB control relay (control-relay.sh) |
