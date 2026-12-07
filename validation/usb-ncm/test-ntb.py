# SPDX-License-Identifier: MIT
"""Compile the candidate serializer and decode its bytes independently."""
from pathlib import Path
import struct
import subprocess
import sys
import zlib

kernel, out = map(Path, sys.argv[1:])
src = (kernel / 'drivers/usb/gadget/function/f_ncm.c').read_text()
hdr = r'''

#include <stdio.h>
#include <stdlib.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include <linux/usb/cdc.h>
#include <assert.h>
#include <zlib.h>
typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
#define BUG() abort()
#define ALIGN(v, a) (((v) + ((a) - 1)) & ~((a) - 1))
#define READ_ONCE(v) (v)
#define GFP_ATOMIC 0
#define ETH_HLEN 14
#define NCM_NDP_HDR_CRC 0x01000000
static void put_unaligned_le16(u16 v, void *dst)
{
	memcpy(dst, &v, 2);
}
static void put_unaligned_le32(u32 v, void *dst)
{
	memcpy(dst, &v, 4);
}
struct sk_buff {
	unsigned len;
	u8 *data;
	void *dev;
};
struct gether {
	int func;
	unsigned fixed_in_len;
};
struct f_ncm {
	struct gether port;
	const struct ndp_parser_opts *parser_opts;
	bool is_crc;
	u16 tx_sequence;
};
#define func_to_ncm(p) ((struct f_ncm *)(p))
static struct sk_buff *alloc_skb(unsigned n, int flag)
{
	struct sk_buff *s = calloc(1, sizeof *s);
	assert(s);
	s->data = malloc(n);
	assert(s->data);
	memset(s->data, 0xfe, n);
	return s;
}
static void *skb_put_zero(struct sk_buff *s, unsigned n)
{
	memset(s->data + s->len, 0, n);
	s->len += n;
	return s->data;
}
static void skb_trim(struct sk_buff *s, unsigned n)
{
	assert(s->len >= n);
	s->len = n;
}
static int skb_copy_bits(struct sk_buff *s, unsigned off, void *p, unsigned n)
{
	assert(off + n <= s->len);
	memcpy(p, s->data + off, n);
	return 0;
}
static void kfree_skb(struct sk_buff *s)
{
	free(s->data);
	free(s);
}
#define dev_consume_skb_any kfree_skb
static u32 crc32_le(u32 init, const u8 *p, unsigned n)
{
	return ~((u32)crc32(~init, p, n));
}
'''
opts = src[src.index('struct ndp_parser_opts {'):src.index('static inline unsigned get_ncm')]
wrap = src[src.index('static struct sk_buff *ncm_wrap_ntb('):src.index('static int ncm_unwrap_ntb(')]
end = r'''

int main(int argc, char **argv)
{
	assert(argc == 4);
	int wide = atoi(argv[1]), crc = atoi(argv[2]), len = atoi(argv[3]);
	struct f_ncm d = { .port.fixed_in_len = 16384,
			   .parser_opts = wide ? &ndp32_opts : &ndp16_opts,
			   .is_crc = crc,
			   .tx_sequence = 37 };
	struct sk_buff *s = alloc_skb(len, 0);
	s->len = len;
	for (int i = 0; i < len; i++)
		s->data[i] = (u8)i;
	struct sk_buff *ntb = ncm_wrap_ntb(&d.port, s);
	assert(ntb && ntb->data[ntb->len] == 0);
	assert(fwrite(ntb->data, 1, ntb->len, stdout) == ntb->len);
	kfree_skb(ntb);
}'''
divisor = next((line for line in src.splitlines() if line.startswith("#define NCM_IN_DIVISOR")), "")
source = out / "wrap-actual.c"
fixture = out / "wrap-actual"
source.write_text(hdr + divisor + "\n" + opts + wrap + end)
subprocess.run(["cc", "-fsanitize=address,undefined", "-Wall", "-Werror", "-O1",
                str(source), "-lz", "-o", str(fixture)], check=True)

for wide in (0, 1):
    for crc in (0, 1):
        for size in (60, 1514):
            ntb = subprocess.check_output([str(fixture), str(wide), str(crc), str(size)])
            width = "I" if wide else "H"
            _, _, sequence, length, ndp = struct.unpack_from("<4sHH" + width * 2, ntb)
            assert sequence == 37 and length == len(ntb) and ndp % 4 == 0
            dpe = ndp + (16 if wide else 8)
            start, datagram_len, zero1, zero2 = struct.unpack_from("<" + width * 4, ntb, dpe)
            assert (zero1, zero2) == (0, 0) and datagram_len == size + crc * 4
            assert (start + 14) % 4 == 0, (wide, crc, size, start)
            data = ntb[start:start + size]
            assert data == bytes(i % 256 for i in range(size))
            if crc:
                assert struct.unpack_from("<I", ntb, start + size)[0] == zlib.crc32(data)
            print(f"PASS NTB{32 if wide else 16} CRC {crc} frame {size} L3 offset {start + 14}")
