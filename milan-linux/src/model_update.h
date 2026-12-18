// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
#ifndef MILAN_MODEL_UPDATE_H
#define MILAN_MODEL_UPDATE_H

#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include "aecp_nvm.h"

// A predecessor layout must be retained: erased records have no ID or length.
// model_update.c freezes ...383's layout and name keys independently of the
// current generated shape. Add an explicit predecessor schema for a new shape.
#define MODEL_UPDATE_FROM UINT64_C(0x001BC5BBEE031383)

struct model_update_target {
	const struct nvm_state *state;  // closed restore owner; rolled back before returning
	const struct aecp_name_run *names;
	size_t name_runs;
	void (*log)(const char *message);
	// The AUDIO_CLUSTER index of each stream port's first cluster: `ports`
	// STREAM_PORT_INPUTs' then as many STREAM_PORT_OUTPUTs'. A predecessor's
	// cluster name goes to the same cluster of the same port.
	const uint16_t *port_base;
	unsigned ports;
};

// Before nvm_file_open, import a known predecessor of this entity if journal
// is absent. Rebuild records for the current shape, validate through its restore
// owner, fold in the binding log, sync snapshots and atomically publish.
// Return 1 imported, 0 current exists/no predecessor, or -errno. Nothing it
// returns stops milan-ctrld: on a failure the entity starts on its own journal
// (defaults), and the predecessor stays where it was. Another model's journal
// is never carried, and the model this one replaces keeps a journal of its own
// for a fallback to its image (model_update.c keep_previous).
int model_update_import(const char *journal, uint64_t model, const struct model_update_target *target);

// Upgrade .26 identity maps already at eight channels once per journal.
int model_update_input_maps(const char *path, uint64_t model);

// Whether a saved entity_name record (len octets) is a former factory default.
// Such a name is not a controller's: the import carries it as it is, and the
// restore at boot keeps the model's default in its place and saves it again.
bool model_update_former_name(const uint8_t *name, unsigned len);

#endif
