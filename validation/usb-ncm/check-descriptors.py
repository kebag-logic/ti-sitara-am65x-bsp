#!/usr/bin/env python3
# Usage: python3 check-descriptors.py DUMP_JSON
# Reads descriptor/configfs JSON; prints PASS or exits nonzero with a failure.
# No device access or privileges required.

"""Check a configfs dump plus BOS and OS 2.0 control-response hex.
Input JSON is emitted by test-gadget.py and test-ms-os-20.c, or assembled
from a read-only configfs export and a host USB capture (see README.md).
"""
import json
from pathlib import Path
import struct
import sys

# USB BOS and Microsoft OS 2.0 descriptor layouts, in octets.
BOS_HEADER_LENGTH = 5
PLATFORM_CAPABILITY_LENGTH = 28
SET_HEADER_LENGTH = 10
SUBSET_HEADER_LENGTH = 8
COMPATIBLE_ID_LENGTH = 20
FUNCTION_OFFSET = SET_HEADER_LENGTH + SUBSET_HEADER_LENGTH
COMPATIBLE_ID_OFFSET = FUNCTION_OFFSET + SUBSET_HEADER_LENGTH
SINGLE_FUNCTION_SET_LENGTH = COMPATIBLE_ID_OFFSET + COMPATIBLE_ID_LENGTH

def require(ok, message):
    if not ok:
        raise ValueError(message)

def check(dump):
    files = dump["files"]
    require(dump["function_order"] == ["uac2.0", "ncm.usb0"], "expected UAC2 then NCM")
    require(files["functions/ncm.usb0/ifname"] == "usb0", "unstable device name")
    require(files["os_desc/use"] == "1" and files["os_desc/use_ms_os_20"] == "1", "OS 2.0 disabled")
    require(files["os_desc/qw_sign"] == "MSFT100", "OS 1.0 signature")
    require(files["functions/ncm.usb0/os_desc/interface.ncm/compatible_id"].rstrip("\0\n") == "WINNCM", "missing WINNCM")
    require(not files["functions/ncm.usb0/os_desc/interface.ncm/sub_compatible_id"].rstrip("\0\n"), "sub-ID must be empty")
    require(int(files["bcdUSB"], 0) >= 0x0201, "BOS not discoverable")
    # UAC2 AC plus one AS interface for each enabled direction.
    def audio_enabled(direction):
        prefix = f"functions/uac2.0/{direction}_"
        return bool(int(files.get(prefix + "channels", "0"), 0) or int(files[prefix + "chmask"], 0))
    ncm_first_interface = 1 + audio_enabled("p") + audio_enabled("c")
    bos, os20_descriptor, setup = (bytes.fromhex(dump[k]) for k in ("bos_hex", "ms_os_20_hex", "setup_hex"))
    require(len(bos) >= BOS_HEADER_LENGTH and bos[:2] == b"\x05\x0f", "missing BOS header")
    require(struct.unpack_from("<H", bos, 2)[0] == len(bos), "BOS total length")
    offset, capability_count, found = BOS_HEADER_LENGTH, 0, []
    while offset < len(bos):
        capability_length = bos[offset]
        require(capability_length >= 3 and offset+capability_length <= len(bos), "bad capability length")
        capability = bos[offset:offset+capability_length]
        require(capability[1] == 16, "capability descriptor type")
        if capability[2] == 5 and capability[4:20] == bytes.fromhex("df60ddd88945c74c9cd2659d9e648a9f"):
            require(len(capability) == PLATFORM_CAPABILITY_LENGTH and capability[3] == 0, "OS 2.0 platform capability")
            found.append(capability)
        offset += capability_length
        capability_count += 1
    require(capability_count == bos[4] and len(found) == 1, "missing/duplicate MS OS 2.0 capability")
    capability = found[0]
    version, total, vendor, alt = struct.unpack_from("<IHBB", capability, 20)
    require(version == 0x06030000 and total == len(os20_descriptor) and alt == 0, "OS capability values")
    require(vendor == int(files["os_desc/b_vendor_code"], 0) != 0, "vendor code")
    require(setup == struct.pack("<BBHHH", 0xc0, vendor, 0, 7, len(os20_descriptor)), "OS 2.0 request")
    require(len(os20_descriptor) == SINGLE_FUNCTION_SET_LENGTH, "expected one function-scoped compatible ID")
    require(struct.unpack_from("<HHIH", os20_descriptor) == (10, 0, version, 46), "set header")
    # The configuration subset names c.1 by its index, 0, not its value.
    require(struct.unpack_from("<HHBBH", os20_descriptor, SET_HEADER_LENGTH) == (8, 1, 0, 0, 36), "configuration subset")
    require(struct.unpack_from("<HHBBH", os20_descriptor, FUNCTION_OFFSET) == (8, 2, ncm_first_interface, 0, 28), "function scope must exclude UAC2")
    require(struct.unpack_from("<HH", os20_descriptor, COMPATIBLE_ID_OFFSET) == (20, 3), "compatible ID header")
    require(os20_descriptor[30:38] == b"WINNCM\0\0" and os20_descriptor[38:] == bytes(8), "WINNCM bytes/sub-ID")

if __name__ == "__main__":
    try:
        check(json.loads(Path(sys.argv[1]).read_text()))
    except (ValueError, KeyError, IndexError, struct.error) as error:
        sys.exit("FAIL: " + str(error))
    print("PASS: NCM configfs, BOS, OS 2.0 set, WINNCM scoped after UAC2")
