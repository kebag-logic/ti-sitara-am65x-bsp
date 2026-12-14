// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
#ifndef MILAN_MODEL_UPDATE_H
#define MILAN_MODEL_UPDATE_H

#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include "aecp_nvm.h"

// A predecessor layout must be retained: erased records have no ID or length.
// model_update.c freezes each predecessor's layout and name keys (its
// predecessors[]: the 24-channel trio from ...383, and the 32-channel models of
// 3.96.29 to 4.0.2-rc12) independently of the current generated shape. A new
// shape adds the one it replaces there, with its frozen schema.
#define MODEL_UPDATE_FROM UINT64_C(0x001BC5BBEE031383)

struct model_update_target {
	const struct nvm_state *state;  // closed restore owner; rolled back before returning
	const struct aecp_name_run *names;
	size_t name_runs;
	void (*log)(const char *message);
};

// Before nvm_file_open, import a known predecessor of this entity if journal
// is absent. Rebuild records for the current shape, validate through its restore
// owner, fold in the binding log, sync snapshots and atomically publish.
// Return 1 imported, 0 current exists/no predecessor, or -errno. A failed
// migration must stop boot: creating a blank journal would mask the retry.
int model_update_import(const char *journal, uint64_t model, const struct model_update_target *target);

// Upgrade .26 identity maps already at eight channels once per journal.
int model_update_input_maps(const char *path, uint64_t model);

// Whether a saved entity_name record (len octets) is a former factory default.
// Such a name is not a controller's: the import carries it as it is, and the
// restore at boot keeps the model's default in its place and saves it again.
bool model_update_former_name(const uint8_t *name, unsigned len);

#endif
