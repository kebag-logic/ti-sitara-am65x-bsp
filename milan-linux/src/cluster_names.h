// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// cluster_names.h - the AUDIO_CLUSTERs' object_names in a file, for the USB
// gadget's channel names.
//
// The USB host's channel n is AUDIO_CLUSTER n-1 (input, STREAM_PORT_INPUT) or
// 31+n (output, STREAM_PORT_OUTPUT): listener.c and talker.c route cluster c
// of port p to USB channel 8p + c. On the SK-AM62B-P1 two input clusters more,
// the jack's, come after the 32 USB ones (AUDIO_CLUSTER 32 and 33), and the
// outputs' follow them (TDM8_CHANNEL_NAMES_EXTRA_INPUTS). The output clusters
// no USB output channel carries come last: the SK's microphone
// (TDM8_CHANNEL_NAMES_EXTRA_OUTPUTS), then on both boards "Loopback 01" and
// "Loopback 02", which name the host's capture channels 33 and 34
// (TDM8_CHANNEL_NAMES_LOOPBACK). tdm8-uac2.sh names the USB channels from
// this file when it builds the gadget at boot, so a host shows the names the
// entity serves, a controller's SET_NAME included. The gadget is never
// rebuilt while running, so a rename reaches USB at the next boot
// (docs/usb-names.md).
//
// The file holds one line per cluster, in descriptor index order: the
// object_name up to its NUL, a control character (a newline in a name) as a
// space. It is replaced whole (written beside, synced, renamed over), so a
// reader finds the earlier list or the new one, never a part.
//
// milan-ctrld posts the names from the control thread after the saved state
// is restored and whenever a name record is saved; a best-effort thread
// writes them, so the control thread never waits on the card. Posts that
// arrive while a write is under way leave only the newest to write.

#ifndef MILAN_CLUSTER_NAMES_H
#define MILAN_CLUSTER_NAMES_H

#include <stdint.h>

// AUDIO_CLUSTERs at most: 8 STREAM_PORTs (4 each way) of up to 16 clusters.
// The models have 66 (PocketBeagle 2: 64 and the USB loopback's two) and 69
// (SK-AM62B-P1: 64, the jack's three, the loopback's two). Not the shape's
// AECP_ENTITY_KEY_CLUSTERS: that counts a STREAM_PORT_INPUT's clusters only,
// the map keys, and an output port's added clusters would be cut from the
// file. milan-ctrld refuses to build for a model with more names than this.
#define CLUSTER_NAMES_MAX 128u
#define CLUSTER_NAME_BYTES 64u   // IEEE 1722.1-2021 7.3.4 object_name

// Start the writer for PATH; NULL writes nothing. 0, or a negative errno.
int cluster_names_start(const char *path, void (*log)(int prio, const char *fmt, ...));

// Copy COUNT object_names (CLUSTER_NAME_BYTES each, NUL-padded or full) to write.
void cluster_names_post(const uint8_t (*names)[CLUSTER_NAME_BYTES], unsigned count);

// The last post written and the writer joined within MS: 0, or -ETIMEDOUT.
int cluster_names_close_within(unsigned ms);

// One line per name into OUT (at least count * (CLUSTER_NAME_BYTES + 1) bytes):
// the file's content. Returns its length.
unsigned cluster_names_format(char *out, const uint8_t (*names)[CLUSTER_NAME_BYTES], unsigned count);

#endif
