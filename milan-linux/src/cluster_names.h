// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// cluster_names.h - the AUDIO_CLUSTERs' object_names in a file, for the USB
// gadget's channel names.
//
// listener.c and talker.c route cluster c (0..7) of stream port p to the USB
// host's channel 8p + c + 1 of its direction. The model's other clusters carry
// no USB channel: on every stream port the stream-port loopback's two after
// those eight ("Loopback In 01", "Loopback In 02" on a STREAM_PORT_INPUT,
// "Loopback Out 01", "Loopback Out 02" on a STREAM_PORT_OUTPUT,
// TDM8_CHANNEL_NAMES_PORT_CHANNELS and TDM8_CHANNEL_NAMES_PORT_EXTRA), and on
// the SK-AM62B-P1 the jack's two among the last input port's
// (TDM8_CHANNEL_NAMES_EXTRA_INPUTS) and its microphone among the last output
// port's (TDM8_CHANNEL_NAMES_EXTRA_OUTPUTS). tdm8-uac2.sh names the USB
// channels from this file when it builds the gadget at boot and passes over
// those, so a host shows the names the entity serves, a controller's SET_NAME
// included. The gadget is never rebuilt while running, so a rename reaches
// USB at the next boot (docs/usb-names.md).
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
// The models have 80 (PocketBeagle 2: 64 and the loopback's two on each of the
// 8 ports) and 83 (SK-AM62B-P1: the jack's three more). Not the shape's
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
