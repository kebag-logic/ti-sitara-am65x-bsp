// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
#define _GNU_SOURCE
#include "model_update.h"
#include "binding_log.h"
#include "nvm_klj2.h"
#include <errno.h>
#include <dirent.h>
#include <fcntl.h>
#include <inttypes.h>
#include <libgen.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/xattr.h>
#include <unistd.h>

// A predecessor's record framing, frozen: each group's first record_id, record
// count and payload octets, the input maps' octets per port, its name runs, and
// whether it has the 24-channel ports (STREAM_PORTs 2 and 3 of four clusters,
// whose formats and maps grow to eight here). Never derive one from the
// current shape: an erased span has no self-description, so only the
// predecessor's own framing finds the records after it.
struct schema {
	struct { unsigned base, count, plen; } groups[NVM_G_COUNT];
	unsigned mapin[4];
	const struct aecp_name_run *names;
	size_t name_runs;
	unsigned records;
	bool ports_24;
};

// Shared by ...383, ...384 and ...0101.
static const struct aecp_name_run names_24[] = {
	{0,0,1,0,0}, {0,0,1,1,1}, {1,0,1,2,0}, {2,0,1,3,0},
	{5,0,5,4,0}, {6,0,5,9,0}, {9,0,1,14,0}, {10,0,6,15,0},
	{20,0,48,21,0}, {26,0,1,69,0}, {36,0,1,70,0}
};
static const struct schema schema_24 = {
	{{NVM_ID_CFG,1,2}, {NVM_ID_SUID,1,8}, {NVM_ID_RATE,1,4},
	 {NVM_ID_CLKS,1,2}, {NVM_ID_MCR,1,66}, {NVM_ID_BIND,5,20},
	 {NVM_ID_FMTI,5,8}, {NVM_ID_FMTO,5,8}, {NVM_ID_PTOF,5,4},
	 {NVM_ID_MAPI,4,0}, {NVM_ID_MAPO,4,320}, {NVM_ID_NAME,71,64}},
	{64,64,32,32}, names_24, sizeof names_24 / sizeof names_24[0], 104u, true
};

// The 32-channel models of 3.96.29 to 4.0.2-rc12: the PocketBeagle 2's
// ...0202, and the SK-AM62B-P1's ...0101 (the jack's two input clusters) and
// ...0102 (and "Jack In"). Their clusters keep their descriptor indices here,
// the loopback's coming after them, so only the name ordinals after the
// clusters move, and name_index finds them by descriptor.
#define GROUPS_32(names) \
	{{NVM_ID_CFG,1,2}, {NVM_ID_SUID,1,8}, {NVM_ID_RATE,1,4}, \
	 {NVM_ID_CLKS,1,2}, {NVM_ID_MCR,1,66}, {NVM_ID_BIND,5,20}, \
	 {NVM_ID_FMTI,5,8}, {NVM_ID_FMTO,5,8}, {NVM_ID_PTOF,5,4}, \
	 {NVM_ID_MAPI,4,0}, {NVM_ID_MAPO,4,320}, {NVM_ID_NAME,names,64}}
static const struct aecp_name_run names_pb2_32[] = {
	{0,0,1,0,0}, {0,0,1,1,1}, {1,0,1,2,0}, {2,0,1,3,0},
	{5,0,5,4,0}, {6,0,5,9,0}, {9,0,1,14,0}, {10,0,6,15,0},
	{20,0,64,21,0}, {26,0,1,85,0}, {36,0,1,86,0}
};
static const struct schema schema_pb2_32 = {
	GROUPS_32(87), {64,64,64,64}, names_pb2_32, sizeof names_pb2_32 / sizeof names_pb2_32[0], 120u, false
};
static const struct aecp_name_run names_sk_jack_out[] = {
	{0,0,1,0,0}, {0,0,1,1,1}, {1,0,1,2,0}, {2,0,1,3,0},
	{5,0,5,4,0}, {6,0,5,9,0}, {9,0,1,14,0}, {10,0,6,15,0},
	{20,0,66,21,0}, {26,0,1,87,0}, {36,0,1,88,0}
};
static const struct schema schema_sk_jack_out = {
	GROUPS_32(89), {64,64,64,80}, names_sk_jack_out, sizeof names_sk_jack_out / sizeof names_sk_jack_out[0], 122u,
	false
};
static const struct aecp_name_run names_sk_jack_in[] = {
	{0,0,1,0,0}, {0,0,1,1,1}, {1,0,1,2,0}, {2,0,1,3,0},
	{5,0,5,4,0}, {6,0,5,9,0}, {9,0,1,14,0}, {10,0,6,15,0},
	{20,0,67,21,0}, {26,0,1,88,0}, {36,0,1,89,0}
};
static const struct schema schema_sk_jack_in = {
	GROUPS_32(90), {64,64,64,80}, names_sk_jack_in, sizeof names_sk_jack_in / sizeof names_sk_jack_in[0], 123u, false
};

#define MODEL_24_CHANNEL UINT64_C(0x024B4C4250420101)
// The current model's input clusters: each STREAM_PORT_INPUT's map has one key
// per cluster of the port (nvm_shape_gen.h)
#define INPUT_CLUSTERS (MILAN_NVM3_MAPIN_ENTRIES_0 + MILAN_NVM3_MAPIN_ENTRIES_1 + MILAN_NVM3_MAPIN_ENTRIES_2 + \
			MILAN_NVM3_MAPIN_ENTRIES_3)
#define MODEL_PB2_32 UINT64_C(0x024B4C4250420202)       // 3.96.29 to 4.0.2-rc12 on the PocketBeagle 2
#define BOARD_PB2 UINT64_C(0x024B4C425042)      // a model's first six octets: whose board's it is
#define BOARD_SK UINT64_C(0x024B4C534B00)
#define OLD_SINKS 5u
#define PATH_BYTES 4096u

// Newest first: the first one this entity has a journal of is carried. A
// predecessor carries into a model of its own board only (board, the model's
// first six octets): another board's clusters are other channels. The
// 24-channel trio carries into any, as it always has. A predecessor's journal
// is archived (archive) except the 24-channel ...0101's, which stays in place.
static const struct predecessor {
	uint64_t model;
	const struct schema *schema;
	uint64_t board;                 // 0: any model's
	bool archive;
} predecessors[] = {
	{MODEL_PB2_32, &schema_pb2_32, BOARD_PB2, true},
	{UINT64_C(0x024B4C534B000102), &schema_sk_jack_in, BOARD_SK, true},
	{UINT64_C(0x024B4C534B000101), &schema_sk_jack_out, BOARD_SK, true},
	{MODEL_24_CHANNEL, &schema_24, 0, false},
	{UINT64_C(0x001BC5BBEE031384), &schema_24, 0, true},
	{MODEL_UPDATE_FROM, &schema_24, 0, true},
};

static void report(const struct model_update_target *t, const char *fmt, ...)
{
	char text[512];
	va_list ap;
	va_start(ap, fmt);
	vsnprintf(text, sizeof text, fmt, ap);
	va_end(ap);
	t->log(text);
}

static unsigned be16(const uint8_t *p) { return ((unsigned)p[0] << 8) | p[1]; }
static uint64_t le64(const uint8_t *p) { return nvm_rd32le(p) | ((uint64_t)nvm_rd32le(p+4) << 32); }

static unsigned old_length(const struct schema *from, unsigned group, unsigned index)
{
	return group == NVM_G_MAPI ? from->mapin[index] : from->groups[group].plen;
}

// Exact predecessor framing, before any value reaches the target owner.
// Whole erased spans count as present; an erased header over dirty payload,
// omitted record, duplicate, foreign ID, bad CRC or wrong layout rejects a slot.
static bool source_valid(const uint8_t *p, const struct predecessor *src)
{
	const struct schema *from = src->schema;
	uint32_t len = 0;
	if (nvm_klj2_check_head(p, &len) != NVM_VD_OK || len > NVM_SLOT_BYTES ||
	    le64(p+20) != NVM_ENTITY_ID || le64(p+28) != src->model ||
	    nvm_rd32le(p+36) != NVM3_LAYOUT || nvm_rd32le(p+12) != from->records ||
	    ~nvm_crc32_update(UINT32_MAX, p, len-4) != nvm_rd32le(p+len-4)) return false;
	unsigned at = NVM_KLJ_HDR;
	for (unsigned g=0; g<NVM_G_COUNT; ++g) {
		for (unsigned k=0; k<from->groups[g].count; ++k) {
			unsigned n = old_length(from,g,k), span = NVM_REC_HDR+n;
			if (at > len-4 || span > len-4-at) return false;
			const uint8_t *r = p+at;
			if (!nvm_all_erased(r, span)) {
				if (be16(r) != NVM_REC_MAGIC || r[2] != NVM3_LAYOUT || r[3] != 0 ||
				    be16(r+4) != from->groups[g].base+k || be16(r+6) != n) return false;
				uint16_t crc = nvm_crc16_update(0xffffu, r, 8);
				if (nvm_crc16_update(crc, r+NVM_REC_HDR, n) != be16(r+8)) return false;
			}
			at += span;
		}
	}
	return ((at+3u)&~3u) == len-4;
}

// A name ordinal can move when descriptors are added or removed. Match the
// descriptor type/index/name field, never the old ordinal in the new model.
static int name_index(const struct model_update_target *t, const struct schema *from, unsigned index)
{
	for (size_t i=0; i<from->name_runs; ++i) {
		const struct aecp_name_run *a = &from->names[i];
		if (index < a->ordinal || index-a->ordinal >= a->count) continue;
		unsigned descriptor = a->index+index-a->ordinal;
		// Cluster names belong to (direction, port, local channel).
		// Ports 2 and 3 grow from four to eight clusters each. The output
		// clusters start after every input port's, which this model counts
		// (its input map keys, one per cluster): 32 on the PocketBeagle 2,
		// 34 on the SK-AM62B-P1, whose jack outputs end its input port 3.
		if (a->type == 20u && from->ports_24) {
			unsigned channel = descriptor % 24u;
			descriptor = (descriptor / 24u) * INPUT_CLUSTERS + channel + (channel >= 20u ? 4u : 0u);
		}
		for (size_t j=0; j<t->name_runs; ++j) {
			const struct aecp_name_run *b = &t->names[j];
			if (a->type == b->type && a->name == b->name && descriptor >= b->index &&
			    descriptor-b->index < b->count) return (int)(b->ordinal+descriptor-b->index);
		}
	}
	return -1;
}

// The exact four legacy identity rows of input port 2 or 3 (and nothing past
// them) under the eight-channel format, or none saved (format: the record with
// its header): its rows 4 to 7 become identity too. Anything else, a controller's
// own map included, stays as it is.
static bool widen_legacy_inputs(uint8_t *rows, unsigned size, unsigned port, const uint8_t *format, unsigned format_len)
{
	const uint8_t wide[] = {2,5,2,32,2,0,96,0};
	if (port < 2 || port > 3 || size < 64 || format_len != sizeof wide) return false;
	if (!nvm_all_erased(format, NVM_REC_HDR + format_len) && memcmp(format + NVM_REC_HDR, wide, sizeof wide) != 0)
		return false;
	uint8_t identity[64];
	for (unsigned ch = 0; ch < 8; ++ch) {
		uint8_t row[] = {0, (uint8_t)port, 0, (uint8_t)ch, 0, (uint8_t)ch, 0, 0};
		memcpy(identity + ch * 8, row, sizeof row);
	}
	if (memcmp(rows, identity, 32) || !nvm_all_erased(rows + 32, size - 32)) return false;
	memcpy(rows + 32, identity + 32, 32);
	return true;
}

// Keep edited rows on each port. Newly added clusters start with the
// identity mapping if the restored AAF format carries their channel.
static void extend_map(uint8_t *rows, unsigned size, unsigned port,
		       unsigned group, const uint8_t *image)
{
	if (port < 2 || port > 3) return;
	struct nvm_rec fmt = nvm_rec_of(group == NVM_G_MAPI ? NVM_G_FMTI : NVM_G_FMTO, port);
	const uint8_t *record = image + NVM_KLJ_HDR + fmt.off;
	unsigned channels = 8;
	if (!nvm_all_erased(record, NVM_REC_HDR + fmt.plen)) {
		const uint8_t *value = record + NVM_REC_HDR;
		channels = ((unsigned)value[4] << 2) | (value[5] >> 6);
	}
	unsigned at = 0;
	while (at < size && !nvm_all_erased(rows + at, 8)) at += 8;
	// Never hide a malformed hole in the predecessor's used rows.
	if (!nvm_all_erased(rows + at, size - at)) return;
	for (unsigned ch = 4; ch < 8 && ch < channels && at + 8 <= size; ++ch) {
		uint8_t row[8] = {0, (uint8_t)port, 0, (uint8_t)ch, 0, (uint8_t)ch, 0, 0};
		memcpy(rows + at, row, sizeof row);
		at += sizeof row;
	}
}

static void carry(const struct model_update_target *t, const struct schema *from, uint8_t *out, unsigned group,
		  unsigned index, const uint8_t *p, unsigned len, bool widen_inputs)
{
	unsigned id = from->groups[group].base+index;
	int dest = group == NVM_G_NAME ? name_index(t,from,index) : (int)index;
	struct nvm_rec r = nvm_rec_of(group, dest < 0 ? UINT32_MAX : (unsigned)dest);
	const char *why = "descriptor/index removed";
	uint8_t payload[NVM_PAYLOAD_MAX];
	if (!r.ok) goto drop;
	memset(payload, NVM_ERASED, r.plen);
	if (group == NVM_G_MAPI || group == NVM_G_MAPO) {
		// A changed map capacity can retain every used row if they fit.
		if (len > r.plen && !nvm_all_erased(p+r.plen, len-r.plen)) {
			why = "map exceeds new capacity";
			goto drop;
		}
	} else if (len != r.plen) {
		why = "payload length changed";
		goto drop;
	}
	memcpy(payload, p, len < r.plen ? len : r.plen);
	// The last two predecessor talkers had a single fixed four-channel
	// format. The same descriptors now have one eight-channel format.
	// Listener formats remain controller-selectable and carry verbatim.
	if (from->ports_24 && group == NVM_G_FMTO && (index == 2 || index == 3)) {
		const uint8_t previous[] = {2,5,2,32,1,0,96,0};
		if (r.plen == sizeof previous && !memcmp(payload, previous, sizeof previous))
			payload[4] = 2;
	}
	if (from->ports_24 && (group == NVM_G_MAPI || group == NVM_G_MAPO)) extend_map(payload,r.plen,index,group,out);
	// Before apply, so the settled value is the widened one. The formats are
	// carried before the maps (group order), so out holds this port's already.
	if (widen_inputs && group == NVM_G_MAPI) {
		struct nvm_rec fmt = nvm_rec_of(NVM_G_FMTI, r.index);
		if (fmt.ok) widen_legacy_inputs(payload, r.plen, r.index, out + NVM_KLJ_HDR + fmt.off, fmt.plen);
	}
	if (t->state->apply(t->state->ctx, group, r.index, payload, r.plen) != NVM_APPLIED) {
		why = "value invalid in new model";
		goto drop;
	}
	uint8_t *record = out+NVM_KLJ_HDR+r.off;
	memcpy(record+NVM_REC_HDR, payload, r.plen);
	nvm_rec_frame(record,r);
	return;
drop:
	report(t,"saved state: drop record %u group %u index %u: %s",id,group,index,why);
}

static int read_file(const char *path, uint8_t *p, size_t size)
{
	int fd = open(path, O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
	if (fd < 0) return -errno;
	struct stat st;
	int rc = fstat(fd,&st) != 0 ? -errno : 0;
	if (rc == 0 && (!S_ISREG(st.st_mode) || st.st_size != (off_t)size)) rc = -EINVAL;
	if (rc == 0 && pread(fd,p,size,0) != (ssize_t)size) rc = -EIO;
	close(fd);
	return rc;
}

// The journal and snapshots are published without replacing an existing path.
// The directory lock serializes importers; a leftover private .import is safe
// to rebuild after a crash. Data is synced before link, then directory metadata.
static int publish(const char *path, const uint8_t *p, size_t n, int dir)
{
	char part[PATH_BYTES];
	if (snprintf(part,sizeof part,"%s.import",path) >= (int)sizeof part) return -ENAMETOOLONG;
	int fd = open(part,O_WRONLY|O_CREAT|O_TRUNC|O_CLOEXEC|O_NOFOLLOW,0600);
	if (fd < 0) return -errno;
	int rc = 0;
	for (size_t done=0; done<n;) {
		ssize_t w = write(fd,p+done,n-done);
		if (w < 0 && errno == EINTR) continue;
		if (w <= 0) { rc = w < 0 ? -errno : -EIO; break; }
		done += (size_t)w;
	}
	if (rc == 0 && fsync(fd) != 0) rc = -errno;
	close(fd);
	if (rc == 0 && link(part,path) != 0) rc = -errno;
	if (unlink(part) != 0 && rc == 0) rc = -errno;
	if (fsync(dir) != 0 && rc == 0) rc = -errno;
	return rc;
}

// model_update_input_maps' receipt that a ...0202 journal's maps were widened,
// kept with the journal's inode on ext4
#define INPUT_MAPS_RECEIPT "user.milan.input-maps-39627"

// Whether model_update_input_maps already ran on this journal: its receipt, in
// the inode's attributes or, where the filesystem has none, beside it
static bool input_maps_repaired(const char *path)
{
	if (getxattr(path, INPUT_MAPS_RECEIPT, NULL, 0) >= 0) return true;
	char receipt[PATH_BYTES];
	struct stat st;
	return snprintf(receipt, sizeof receipt, "%s.maps-39627", path) < (int)sizeof receipt && lstat(receipt, &st) == 0;
}

static int archive(const char *path, const uint8_t *p, size_t n, int dir)
{
	char aside[PATH_BYTES];
	if (snprintf(aside,sizeof aside,"%s.migrated",path) >= (int)sizeof aside) return -ENAMETOOLONG;
	int rc = publish(aside,p,n,dir);
	if (rc == 0) {
		// The copy takes the original's place: it takes its receipt too, or
		// the fallback binary would widen a deliberate four-row map again
		char receipt[2];
		ssize_t r = getxattr(path,INPUT_MAPS_RECEIPT,receipt,sizeof receipt);
		if (r >= 0 && setxattr(aside,INPUT_MAPS_RECEIPT,receipt,(size_t)r,0) != 0) return -errno;
		// Atomically rename the original to .migrated and put the independent
		// copy at its old path. Both paths exist before and after the exchange,
		// including a power cut: an unmodified fallback binary has no gap.
		if (renameat2(AT_FDCWD,path,AT_FDCWD,aside,RENAME_EXCHANGE) != 0) return -errno;
		return fsync(dir) != 0 ? -errno : 0;
	}
	if (rc != -EEXIST) return rc;
	// A retry after interruption must see the same snapshot. An older archive
	// from a different migration is never silently replaced.
	uint8_t *old = malloc(n);
	if (old == NULL) return -ENOMEM;
	rc = read_file(aside,old,n);
	if (rc == 0 && memcmp(old,p,n) != 0) rc = -ESTALE;
	free(old);
	return rc;
}

static int migrate(const char *journal, const char *from, const struct predecessor *src, int dir,
		   const struct model_update_target *t)
{
	const uint64_t source_model = src->model;
	uint8_t *image = malloc(NVM_JOURNAL_SIZE), *out = malloc(NVM_JOURNAL_SIZE);
	if (image == NULL || out == NULL) { free(image); free(out); return -ENOMEM; }
	int rc = read_file(from,image,NVM_JOURNAL_SIZE);
	if (rc == -ENOENT) { rc = 0; goto done; }
	if (rc != 0) goto done;
	bool a = source_valid(image,src), b = source_valid(image+NVM_SLOT_BYTES,src);
	// A predecessor that ran but was never edited saved no container: both
	// slots erased. That is an empty saved state, not a damaged one: its
	// records are all absent, and its binding log alone may hold bindings.
	const bool blank = !a && !b && nvm_all_erased(image,NVM_JOURNAL_SIZE);
	if (!a && !b && !blank) {
		report(t,"saved state: predecessor %s has no valid container for this entity",from);
		rc = -EINVAL;
		goto done;
	}
	const uint8_t *chosen = image;
	if (!blank && (!a || (b && (int32_t)(nvm_klj2_seq(image+NVM_SLOT_BYTES)-nvm_klj2_seq(image)) > 0)))
		chosen += NVM_SLOT_BYTES;

	char logpath[PATH_BYTES];
	if (snprintf(logpath,sizeof logpath,"%s.bindings",from) >= (int)sizeof logpath) { rc=-ENAMETOOLONG; goto done; }
	uint8_t logimage[OLD_SINKS*2*BINDING_LOG_SLOT];
	int logrc = read_file(logpath,logimage,sizeof logimage);
	if (logrc != 0 && logrc != -ENOENT) { rc=logrc; goto done; }
	// Read-only: never call binding_log_open on a predecessor, since its
	// size repair would destroy a fallback image's differently sized log.
	struct binding_log log = {.fd=-1,.model_id=source_model,.n_sinks=OLD_SINKS};
	if (logrc == 0) {
		log.fd = open(logpath,O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
		if (log.fd < 0) { rc=-errno; goto done; }
	}
	// A ...0202 journal its own binary never repaired still has the legacy
	// four-row input maps of ports 2 and 3. The current model has no repair
	// of its own (model_update_input_maps acts on ...0202 alone), so widen them
	// here, as that binary would have, or their channels 4 to 7 stay unmapped.
	const bool widen = source_model == MODEL_PB2_32 && !input_maps_repaired(from);
	memset(out,NVM_ERASED,NVM_JOURNAL_SIZE);
	nvm_klj2_blank(out);
	unsigned at = NVM_KLJ_HDR;
	for (unsigned g=0; g<NVM_G_COUNT; ++g) {
		for (unsigned k=0; k<src->schema->groups[g].count; ++k) {
			unsigned len = old_length(src->schema,g,k);
			const uint8_t *record = chosen+at;
			uint8_t latest[BINDING_LOG_PAYLOAD];
			if (g == NVM_G_BIND && binding_log_latest(&log,k,latest)) carry(t,src->schema,out,g,k,latest,sizeof latest,widen);
			else if (!nvm_all_erased(record,NVM_REC_HDR+len)) carry(t,src->schema,out,g,k,record+NVM_REC_HDR,len,widen);
			at += NVM_REC_HDR+len;
		}
	}
	binding_log_close(&log);
	// Rejected maps can affect format settlement. Remove any copied scalar
	// whose effective value changed; never publish a value the owner discarded.
	if (t->state->settle(t->state->ctx) == NVM_FAULT) rc=-EINVAL;
	for (struct nvm_rec r=nvm_rec_first(); rc == 0 && r.ok; r=nvm_rec_next(r)) {
		uint8_t *record = out+NVM_KLJ_HDR+r.off, value[NVM_PAYLOAD_MAX];
		if (nvm_all_erased(record,NVM_REC_HDR+r.plen)) continue;
		if (!t->state->latch(t->state->ctx,r.group,r.index,value,r.plen) ||
		    memcmp(value,record+NVM_REC_HDR,r.plen) != 0) {
			report(t,"saved state: drop record %u group %u index %u: changed during settlement",r.id,r.group,r.index);
			memset(record,NVM_ERASED,NVM_REC_HDR+r.plen);
		}
	}
	// Both walks reset even after a validation failure. The regular store
	// subsequently restores only the newly committed container.
	int rb = t->state->rollback(t->state->ctx,NVM_W_BIND);
	int rd = t->state->rollback(t->state->ctx,NVM_W_D3);
	if (rb != 0 || rd != 0) rc=-EINVAL;
	if (rc != 0) goto done;
	nvm_klj2_seal(out);
	if (nvm_klj2_check(out,NVM_SLOT_BYTES) != NVM_VD_OK) { rc=-EINVAL; goto done; }
	// Archive the original files with an atomic exchange, keeping independent
	// rollback copies at their original paths for an unmodified old binary.
	if (src->archive) {
		rc = archive(from,image,NVM_JOURNAL_SIZE,dir);
		if (rc == 0 && logrc == 0) rc=archive(logpath,logimage,sizeof logimage,dir);
	}
	if (rc == 0) rc=publish(journal,out,NVM_JOURNAL_SIZE,dir);
	if (rc == 0) {
		report(t,"saved state: %s carried from model %016" PRIx64, journal, source_model);
		rc=1;
	}
done:
	free(out);
	free(image);
	return rc;
}

// A .26 journal may already have the eight-channel format and the exact
// four legacy identity rows. Write a new KLJ3 generation into the other slot
// and sync it before marking this journal inode upgraded. Controller edits
// made after this upgrade, including a deliberate four-row map, survive boot.
static bool repair_wide_inputs(uint8_t *slot)
{
	bool changed = false;
	for (unsigned port = 2; port <= 3; ++port) {
		struct nvm_rec fmt = nvm_rec_of(NVM_G_FMTI, port);
		struct nvm_rec map = nvm_rec_of(NVM_G_MAPI, port);
		if (!fmt.ok || !map.ok || fmt.plen != 8 || map.plen != 64) continue;
		uint8_t *record = slot + NVM_KLJ_HDR + map.off;
		if (!widen_legacy_inputs(record + NVM_REC_HDR, map.plen, port, slot + NVM_KLJ_HDR + fmt.off, fmt.plen)) continue;
		nvm_rec_frame(record, map);
		changed = true;
	}
	return changed;
}

int model_update_input_maps(const char *path, uint64_t model)
{
	if (!path || model != MODEL_PB2_32) return 0;
	const char marker[] = INPUT_MAPS_RECEIPT;
	int fd = open(path, O_RDWR | O_CREAT | O_NOFOLLOW | O_CLOEXEC, 0600);
	if (fd < 0) return -errno;
	int rc = flock(fd, LOCK_EX) == 0 ? 0 : -errno;
	uint8_t *image = NULL;
	struct stat st;
	if (rc) goto done;
	if (fgetxattr(fd, marker, NULL, 0) >= 0) goto done;
	// ext4 keeps the receipt with the inode. On filesystems without user
	// attributes use the same path-based convention as the binding log.
	bool sidecar = errno == EOPNOTSUPP;
	char receipt[PATH_BYTES];
	if (sidecar) {
		if (snprintf(receipt, sizeof receipt, "%s.maps-39627", path) >= (int)sizeof receipt) {
			rc = -ENAMETOOLONG; goto done;
		}
		if (lstat(receipt, &st) == 0) goto done;
		if (errno != ENOENT) { rc = -errno; goto done; }
	} else if (errno != ENODATA) { rc = -errno; goto done; }
	if (fstat(fd, &st) != 0) { rc = -errno; goto done; }
	if (st.st_size == NVM_JOURNAL_SIZE) {
		image = malloc(NVM_JOURNAL_SIZE);
		if (!image) { rc = -ENOMEM; goto done; }
		if (pread(fd, image, NVM_JOURNAL_SIZE, 0) != NVM_JOURNAL_SIZE) { rc = -EIO; goto done; }
		uint8_t *b = image + NVM_SLOT_BYTES;
		bool va = nvm_klj2_check(image, NVM_SLOT_BYTES) == NVM_VD_OK;
		bool vb = nvm_klj2_check(b, NVM_SLOT_BYTES) == NVM_VD_OK;
		uint8_t *active = vb && (!va || (int32_t)(nvm_klj2_seq(b) - nvm_klj2_seq(image)) > 0) ? b : image;
		if ((va || vb) && repair_wide_inputs(active)) {
			nvm_klj2_header(active, nvm_klj2_seq(active) + 1u);
			nvm_klj2_seal(active);
			if (nvm_klj2_check(active, NVM_SLOT_BYTES) != NVM_VD_OK ||
			    pwrite(fd, active, NVM_IMG_LEN, active == b ? 0 : NVM_SLOT_BYTES) != NVM_IMG_LEN ||
			    fdatasync(fd) != 0) { rc = -EIO; goto done; }
			rc = 1;
		}
	}
	if (sidecar) {
		char directory[PATH_BYTES];
		strcpy(directory, receipt);
		int dir = open(dirname(directory), O_DIRECTORY | O_RDONLY | O_CLOEXEC);
		if (dir < 0) { rc = -errno; goto done; }
		int saved = publish(receipt, (const uint8_t *)"1", 1, dir);
		close(dir);
		if (saved < 0) rc = saved;
	} else if (fsetxattr(fd, marker, "1", 1, XATTR_CREATE) != 0 || fsync(fd) != 0) {
		rc = -errno;
	}
done:
	free(image);
	close(fd);
	return rc;
}

// An unregistered predecessor cannot be decoded safely: erased spans have no
// lengths. Refuse rather than create a blank current journal and strand state.
static int unknown_predecessor(const char *parent, uint64_t model, const struct model_update_target *t)
{
	DIR *d = opendir(parent);
	if (d == NULL) return -errno;
	int rc = 0;
	for (;;) {
		errno = 0;
		struct dirent *entry = readdir(d);
		if (entry == NULL) {
			if (errno != 0) rc = -errno;
			break;
		}
		const char *name = entry->d_name;
		if (strncmp(name,"journal-",8) != 0) continue;
		char *end;
		errno = 0;
		uint64_t id = strtoull(name+8,&end,16);
		if (errno != 0 || end == name+8 || strcmp(end,".bin") != 0 || id == model) continue;
		char path[PATH_BYTES];
		if (snprintf(path,sizeof path,"%s/%s",parent,name) >= (int)sizeof path) { rc=-ENAMETOOLONG; break; }
		int fd = open(path,O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
		if (fd < 0) { rc=-errno; break; }
		struct stat st;
		if (fstat(fd,&st) != 0) rc=-errno;
		if (rc == 0 && S_ISREG(st.st_mode) && st.st_size >= 2*NVM_KLJ_HDR) {
			for (unsigned slot=0; slot<2; ++slot) {
				uint8_t header[NVM_KLJ_HDR];
				if (pread(fd,header,sizeof header,slot*(st.st_size/2)) != (ssize_t)sizeof header) { rc=-EIO; break; }
				if (nvm_rd32le(header) == NVM_KLJ3_MAGIC && le64(header+20) == NVM_ENTITY_ID &&
				    le64(header+28) == id) {
					report(t,"saved state: predecessor %s requires a registered source schema",path);
					rc=-ENOTSUP;
					break;
				}
			}
		}
		close(fd);
		if (rc != 0) break;
	}
	closedir(d);
	return rc;
}

// The model of a predecessor journal's newest container: of the slot headers
// for this entity, the one with the later sequence number (as the store and
// migrate choose), or 0 (none, an erased file included). A board that kept
// the fixed name across a model change can hold an older model in the other
// slot: that one is stale.
static uint64_t journal_model(const char *path)
{
	int fd = open(path,O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
	if (fd < 0) return 0;
	uint64_t found = 0;
	uint32_t seq = 0;
	for (unsigned slot=0; slot<2; ++slot) {
		uint8_t header[NVM_KLJ_HDR];
		if (pread(fd,header,sizeof header,(off_t)slot*NVM_SLOT_BYTES) == (ssize_t)sizeof header &&
		    nvm_rd32le(header) == NVM_KLJ3_MAGIC && le64(header+20) == NVM_ENTITY_ID &&
		    (found == 0 || (int32_t)(nvm_klj2_seq(header)-seq) > 0)) {
			found = le64(header+28);
			seq = nvm_klj2_seq(header);
		}
	}
	close(fd);
	return found;
}

// A fixed-name journal the current model already wrote (an earlier image of
// this model, before milan-bridge.sh gave each model its own name): copied as
// it is, with its binding log, to this model's name. The fixed name stays for
// a fallback image. The journal goes first: a binding log published without
// it would be an orphan that stops every later import (-EEXIST).
static int adopt(const char *journal, const char *legacy, int dir, const struct model_update_target *t)
{
	char from[PATH_BYTES], to[PATH_BYTES];
	if (snprintf(from,sizeof from,"%s.bindings",legacy) >= (int)sizeof from ||
	    snprintf(to,sizeof to,"%s.bindings",journal) >= (int)sizeof to) return -ENAMETOOLONG;
	uint8_t log[OLD_SINKS*2*BINDING_LOG_SLOT];
	uint8_t *image = malloc(NVM_JOURNAL_SIZE);
	if (image == NULL) return -ENOMEM;
	int rc = read_file(legacy,image,NVM_JOURNAL_SIZE);
	int logrc = rc == 0 ? read_file(from,log,sizeof log) : 0;
	if (rc == 0 && logrc != 0 && logrc != -ENOENT) rc = logrc;
	if (rc == 0) rc = publish(journal,image,NVM_JOURNAL_SIZE,dir);
	if (rc == 0 && logrc == 0) rc = publish(to,log,sizeof log,dir);
	free(image);
	if (rc != 0) return rc;
	report(t,"saved state: %s copied from %s, this model's own",journal,legacy);
	return 1;
}

// A provisioned board's journal has a fixed name, journal-soc-<id>.bin
// (bridge-provision.sh), which milan-bridge.sh gives each model its own copy
// of: journal-soc-<id>-<model>.bin. Its predecessor is then the fixed name
// itself, whatever model wrote it: the file's own header says which. legacy
// gets that path, or "" when the journal's name is not of that form.
static int legacy_journal(const char *journal, uint64_t model, char *legacy, size_t size)
{
	legacy[0] = '\0';
	char suffix[32];
	snprintf(suffix,sizeof suffix,"-%" PRIX64 ".bin",model);
	const char *base = strrchr(journal,'/');
	base = base != NULL ? base+1 : journal;
	size_t n = strlen(base), k = strlen(suffix);
	if (strncmp(base,"journal-soc-",12) != 0 || n <= 12+k || strcmp(base+n-k,suffix) != 0) return 0;
	size_t keep = strlen(journal)-k;
	if (keep+4 >= size) return -ENAMETOOLONG;
	memcpy(legacy,journal,keep);
	strcpy(legacy+keep,".bin");
	return 0;
}

int model_update_import(const char *journal, uint64_t model, const struct model_update_target *t)
{
	if (journal == NULL || model == MODEL_UPDATE_FROM) return 0;
	struct stat st;
	if (lstat(journal,&st) == 0) return 0;
	if (errno != ENOENT) return -errno;
	if (t == NULL || t->state == NULL || t->log == NULL || model != NVM_MODEL_ID) return -EINVAL;
	// Custom -N paths are supported: the predecessor is still the canonical
	// model journal beside the requested destination, independent of spelling.
	char directory[PATH_BYTES], from[PATH_BYTES], logpath[PATH_BYTES];
	if (strlen(journal) >= sizeof directory) return -ENAMETOOLONG;
	strcpy(directory,journal);
	char *parent = dirname(directory);
if (snprintf(logpath,sizeof logpath,"%s.bindings",journal) >= (int)sizeof logpath) return -ENAMETOOLONG;
	int dir = open(parent,O_RDONLY|O_DIRECTORY|O_CLOEXEC);
	if (dir < 0) return -errno;
	int rc = flock(dir,LOCK_EX) != 0 ? -errno : 0;
	if (rc == 0 && lstat(journal,&st) == 0) goto done;
	if (rc == 0 && errno != ENOENT) rc=-errno;
	// An orphan current binding log might contain acknowledged state. Do not
	// overwrite it or publish a journal that would be overridden by it.
	if (rc == 0 && lstat(logpath,&st) == 0) rc=-EEXIST;
	else if (rc == 0 && errno != ENOENT) rc=-errno;
	// predecessors[] is in chronological order, newest first, not a numeric
	// comparison of model IDs. A new shape adds its own frozen schema there.
	char legacy[PATH_BYTES];
	if (rc == 0) rc=legacy_journal(journal,model,legacy,sizeof legacy);
	if (rc == 0 && legacy[0] != '\0' && lstat(legacy,&st) == 0) {
		// the fixed name's model: its newest header's, or for an erased file
		// (never edited) this board's newest predecessor, for its binding log
		// alone. This model's own is copied (adopt), a predecessor's carried.
		const uint64_t was = journal_model(legacy);
		const struct predecessor *found = NULL;
		for (size_t i=0; i<sizeof predecessors/sizeof predecessors[0] && found == NULL; ++i) {
			const struct predecessor *p = &predecessors[i];
			if (model == p->model || (p->board != 0 && model >> 16 != p->board)) continue;
			if (was == p->model || (was == 0 && p->board != 0)) found = p;
		}
		if (was == model) {
			rc=adopt(journal,legacy,dir,t);
		} else if (found != NULL) {
			rc=migrate(journal,legacy,found,dir,t);
		} else if (was != 0 && was != model) {
			report(t,"saved state: predecessor %s requires a registered source schema",legacy);
			rc=-ENOTSUP;
		}
	} else if (rc == 0 && legacy[0] != '\0' && errno != ENOENT) {
		rc=-errno;
	}
	for (size_t i=0; rc == 0 && i<sizeof predecessors/sizeof predecessors[0]; ++i) {
		const struct predecessor *p = &predecessors[i];
		if (model == p->model || (p->board != 0 && model >> 16 != p->board)) continue;
		if (snprintf(from,sizeof from,"%s/journal-%" PRIX64 ".bin",parent,p->model) >= (int)sizeof from) {
			rc=-ENAMETOOLONG;
			break;
		}
		rc=migrate(journal,from,p,dir,t);
	}
	if (rc == 0) rc=unknown_predecessor(parent,model,t);
done:
	close(dir);
	return rc;
}

// The entity_name the model's earlier strings gave by default.
static const char *const former_names[] = { "PocketBeagle 2 bridge" };

bool model_update_former_name(const uint8_t *name, unsigned len)
{
	for (size_t k = 0; k < sizeof former_names / sizeof former_names[0]; ++k) {
		size_t n = strlen(former_names[k]);
		if (len >= n && memcmp(name, former_names[k], n) == 0) {
			bool padded = true;
			for (unsigned i = (unsigned)n; i < len; ++i) {
				padded = padded && name[i] == 0;
			}
			if (padded) {
				return true;
			}
		}
	}
	return false;
}
