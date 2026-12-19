// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
#define _GNU_SOURCE
#include "model_update.h"
#include "binding_log.h"
#include "nvm_klj2.h"
#include <ctype.h>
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

// Frozen 24-channel schema shared by ...383, ...384 and ...0101.
// Never substitute the new shape here: an erased span has no self-description.
static const struct { unsigned base, count, plen; } old_groups[] = {
	{NVM_ID_CFG,1,2}, {NVM_ID_SUID,1,8}, {NVM_ID_RATE,1,4},
	{NVM_ID_CLKS,1,2}, {NVM_ID_MCR,1,66}, {NVM_ID_BIND,5,20},
	{NVM_ID_FMTI,5,8}, {NVM_ID_FMTO,5,8}, {NVM_ID_PTOF,5,4},
	{NVM_ID_MAPI,4,0}, {NVM_ID_MAPO,4,320}, {NVM_ID_NAME,71,64}
};
static const unsigned old_mapin[] = {64,64,32,32};
static const struct aecp_name_run old_names[] = {
	{0,0,1,0,0}, {0,0,1,1,1}, {1,0,1,2,0}, {2,0,1,3,0},
	{5,0,5,4,0}, {6,0,5,9,0}, {9,0,1,14,0}, {10,0,6,15,0},
	{20,0,48,21,0}, {26,0,1,69,0}, {36,0,1,70,0}
};
#define MODEL_24_CHANNEL UINT64_C(0x024B4C4250420101)
#define OLD_SINKS 5u
#define OLD_RECORDS 104u
#define PATH_BYTES 4096u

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

static unsigned old_length(unsigned group, unsigned index)
{
	return group == NVM_G_MAPI ? old_mapin[index] : old_groups[group].plen;
}

// Exact predecessor framing, before any value reaches the target owner.
// Whole erased spans count as present; an erased header over dirty payload,
// omitted record, duplicate, foreign ID, bad CRC or wrong layout rejects a slot.
static bool source_valid(const uint8_t *p, uint64_t source_model)
{
	uint32_t len = 0;
	if (nvm_klj2_check_head(p, &len) != NVM_VD_OK || len > NVM_SLOT_BYTES ||
	    le64(p+20) != NVM_ENTITY_ID || le64(p+28) != source_model ||
	    nvm_rd32le(p+36) != NVM3_LAYOUT || nvm_rd32le(p+12) != OLD_RECORDS ||
	    ~nvm_crc32_update(UINT32_MAX, p, len-4) != nvm_rd32le(p+len-4)) return false;
	unsigned at = NVM_KLJ_HDR;
	for (unsigned g=0; g<NVM_G_COUNT; ++g) {
		for (unsigned k=0; k<old_groups[g].count; ++k) {
			unsigned n = old_length(g,k), span = NVM_REC_HDR+n;
			if (at > len-4 || span > len-4-at) return false;
			const uint8_t *r = p+at;
			if (!nvm_all_erased(r, span)) {
				if (be16(r) != NVM_REC_MAGIC || r[2] != NVM3_LAYOUT || r[3] != 0 ||
				    be16(r+4) != old_groups[g].base+k || be16(r+6) != n) return false;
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
static int name_index(const struct model_update_target *t, unsigned index)
{
	for (size_t i=0; i<sizeof old_names/sizeof old_names[0]; ++i) {
		const struct aecp_name_run *a = &old_names[i];
		if (index < a->ordinal || index-a->ordinal >= a->count) continue;
		unsigned descriptor = a->index+index-a->ordinal;
		// Cluster names belong to (direction, port, local channel): the
		// predecessor's ports have 8, 8, 4 and 4 clusters each way, this
		// model's start where the target says, with clusters of their own
		// after those.
		if (a->type == 20u) {
			static const unsigned first[] = {0u, 8u, 16u, 20u};
			unsigned output = descriptor / 24u, channel = descriptor % 24u, port = 3u;
			while (channel < first[port]) --port;
			if (output > 1u || t->port_base == NULL || port >= t->ports) return -1;
			descriptor = t->port_base[output * t->ports + port] + channel - first[port];
		}
		for (size_t j=0; j<t->name_runs; ++j) {
			const struct aecp_name_run *b = &t->names[j];
			if (a->type == b->type && a->name == b->name && descriptor >= b->index &&
			    descriptor-b->index < b->count) return (int)(b->ordinal+descriptor-b->index);
		}
	}
	return -1;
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

static void carry(const struct model_update_target *t, uint8_t *out, unsigned group,
		  unsigned index, const uint8_t *p, unsigned len)
{
	unsigned id = old_groups[group].base+index;
	int dest = group == NVM_G_NAME ? name_index(t,index) : (int)index;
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
	if (group == NVM_G_FMTO && (index == 2 || index == 3)) {
		const uint8_t previous[] = {2,5,2,32,1,0,96,0};
		if (r.plen == sizeof previous && !memcmp(payload, previous, sizeof previous))
			payload[4] = 2;
	}
	if (group == NVM_G_MAPI || group == NVM_G_MAPO) extend_map(payload,r.plen,index,group,out);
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

static int archive(const char *path, const uint8_t *p, size_t n, int dir)
{
	char aside[PATH_BYTES];
	if (snprintf(aside,sizeof aside,"%s.migrated",path) >= (int)sizeof aside) return -ENAMETOOLONG;
	int rc = publish(aside,p,n,dir);
	if (rc == 0) {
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

static int migrate(const char *journal, const char *from, uint64_t source_model, int dir, const struct model_update_target *t)
{
	uint8_t *image = malloc(NVM_JOURNAL_SIZE), *out = malloc(NVM_JOURNAL_SIZE);
	if (image == NULL || out == NULL) { free(image); free(out); return -ENOMEM; }
	int rc = read_file(from,image,NVM_JOURNAL_SIZE);
	if (rc == -ENOENT) { rc = 0; goto done; }
	if (rc != 0) goto done;
	bool a = source_valid(image,source_model), b = source_valid(image+NVM_SLOT_BYTES,source_model);
	if (!a && !b) {
		report(t,"saved state: predecessor %s has no valid container for this entity",from);
		rc = -EINVAL;
		goto done;
	}
	const uint8_t *chosen = image;
	if (!a || (b && (int32_t)(nvm_klj2_seq(image+NVM_SLOT_BYTES)-nvm_klj2_seq(image)) > 0))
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
	memset(out,NVM_ERASED,NVM_JOURNAL_SIZE);
	nvm_klj2_blank(out);
	unsigned at = NVM_KLJ_HDR;
	for (unsigned g=0; g<NVM_G_COUNT; ++g) {
		for (unsigned k=0; k<old_groups[g].count; ++k) {
			unsigned len = old_length(g,k);
			const uint8_t *record = chosen+at;
			uint8_t latest[BINDING_LOG_PAYLOAD];
			if (g == NVM_G_BIND && binding_log_latest(&log,k,latest)) carry(t,out,g,k,latest,sizeof latest);
			else if (!nvm_all_erased(record,NVM_REC_HDR+len)) carry(t,out,g,k,record+NVM_REC_HDR,len);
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
	if (source_model != MODEL_24_CHANNEL) {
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
		uint8_t *format = slot + NVM_KLJ_HDR + fmt.off;
		const uint8_t wide[] = {2,5,2,32,2,0,96,0};
		if (!nvm_all_erased(format, NVM_REC_HDR + fmt.plen) &&
		    memcmp(format + NVM_REC_HDR, wide, sizeof wide) != 0) continue;
		uint8_t *record = slot + NVM_KLJ_HDR + map.off;
		uint8_t *rows = record + NVM_REC_HDR;
		uint8_t identity[64];
		for (unsigned ch = 0; ch < 8; ++ch) {
			uint8_t row[] = {0, port, 0, ch, 0, ch, 0, 0};
			memcpy(identity + ch * 8, row, sizeof row);
		}
		if (memcmp(rows, identity, 32) || !nvm_all_erased(rows + 32, 32)) continue;
		memcpy(rows + 32, identity + 32, 32);
		nvm_rec_frame(record, map);
		changed = true;
	}
	return changed;
}

int model_update_input_maps(const char *path, uint64_t model)
{
	if (!path || model != UINT64_C(0x024B4C4250420202)) return 0;
	const char marker[] = "user.milan.input-maps-39627";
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

// The three 24-channel shipping models share this frozen layout. This is chronological
// order, not a numeric comparison of vendor model hashes. New shapes
// must retain their own schemas alongside this one.
static const uint64_t predecessors[] = {MODEL_24_CHANNEL, UINT64_C(0x001BC5BBEE031384), MODEL_UPDATE_FROM};

static bool registered(uint64_t id)
{
	for (size_t i=0; i<sizeof predecessors/sizeof predecessors[0]; ++i) if (predecessors[i] == id) return true;
	return false;
}

// A provisioned board's fixed journal-soc-<id>.bin, of which milan-bridge.sh
// gives each model its own journal-soc-<id>-<model>.bin: its path, if journal
// is such a name
static bool fixed_name(const char *journal, uint64_t model, char *fixed, size_t size)
{
	const char *base = strrchr(journal,'/');
	base = base != NULL ? base+1 : journal;
	char suffix[32];
	snprintf(suffix,sizeof suffix,"-%" PRIX64 ".bin",model);
	size_t n = strlen(base), k = strlen(suffix);
	if (strncmp(base,"journal-soc-",12) != 0 || n <= 12+k || strcmp(base+n-k,suffix) != 0) return false;
	size_t keep = strlen(journal)-k;
	if (keep+4 >= size) return false;
	memcpy(fixed,journal,keep);
	strcpy(fixed+keep,".bin");
	return true;
}

// Whether path is a journal that holds nothing: a regular file of a whole
// journal, every byte erased, as keep_previous creates. Anything else, a file
// that cannot be read in full included, may hold settings: false.
static bool blank_journal(const char *path)
{
	// O_NONBLOCK: a FIFO in its place must not hold up the boot
	int fd = open(path,O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
	if (fd < 0) return false;
	struct stat st;
	uint8_t *image = malloc(NVM_JOURNAL_SIZE);
	bool blank = image != NULL && fstat(fd,&st) == 0 && S_ISREG(st.st_mode) && st.st_size == NVM_JOURNAL_SIZE &&
		     pread(fd,image,NVM_JOURNAL_SIZE,0) == (ssize_t)NVM_JOURNAL_SIZE &&
		     nvm_all_erased(image,NVM_JOURNAL_SIZE);
	free(image);
	close(fd);
	return blank;
}

// Whether another model's journal is beside this one: a journal-<model>.bin
// of a model with no frozen schema here (the 32-channel models this one
// replaces: the loopback's clusters changed the model each time), on a
// provisioned board a journal-soc-<id>-<model>.bin of another model or the
// fixed journal-soc-<id>.bin, whatever any of them holds, unless it is blank
// (blank_journal: it holds no settings, and keep_previous may have made it).
// Their settings are not carried: this model starts on its defaults in its own
// journal. Each is named once, at the warning level, and never written, so a
// fallback to the image that wrote it finds it as it was. A directory that
// cannot be read counts as holding one: nothing is carried then either.
static bool other_model_journals(const char *parent, const char *journal, uint64_t model,
				 const struct model_update_target *t)
{
	bool found = false;
	char fixed[PATH_BYTES], stem[PATH_BYTES] = "journal-";
	const bool provisioned = fixed_name(journal,model,fixed,sizeof fixed);
	if (provisioned) {
		// "journal-soc-<id>-", which another model's journal of this board begins with
		const char *base = strrchr(fixed,'/');
		base = base != NULL ? base+1 : fixed;
		snprintf(stem,sizeof stem,"%.*s-",(int)(strlen(base)-4),base);
	}
	DIR *d = opendir(parent);
	if (d == NULL) {
		report(t,"saved state: %s cannot be read (%s): this model starts on its defaults",parent,strerror(errno));
		return true;
	}
	for (;;) {
		errno = 0;
		struct dirent *entry = readdir(d);
		if (entry == NULL) {
			if (errno != 0) {
				report(t,"saved state: %s cannot be read (%s): this model starts on its defaults",parent,
				       strerror(errno));
				found = true;
			}
			break;
		}
		const char *name = entry->d_name;
		const char *digits = NULL;
		if (strncmp(name,"journal-",8) == 0 && isxdigit((unsigned char)name[8])) digits = name+8;
		else if (provisioned && strncmp(name,stem,strlen(stem)) == 0) digits = name+strlen(stem);
		if (digits == NULL || !isxdigit((unsigned char)digits[0])) continue;
		char *end;
		errno = 0;
		uint64_t id = strtoull(digits,&end,16);
		if (errno != 0 || end == digits || strcmp(end,".bin") != 0 || id == model || registered(id)) continue;
		char path[PATH_BYTES];
		if (snprintf(path,sizeof path,"%s/%s",parent,name) < (int)sizeof path && blank_journal(path)) continue;
		report(t,"saved state: %s/%s is model %016" PRIx64 "'s journal, whose settings this model does not carry: "
		       "it starts on its defaults, and leaves that file as it is",parent,name,id);
		found = true;
	}
	closedir(d);
	struct stat st;
	if (provisioned && (lstat(fixed,&st) == 0 || errno != ENOENT) && !blank_journal(fixed)) {
		report(t,"saved state: %s is an earlier image's journal, whose settings this model does not carry: "
		       "it starts on its defaults, and leaves that file as it is",fixed);
		found = true;
	}
	return found;
}

// The models each one replaces on its board, whose images the other slot may
// hold: the image before this one, and the one before that. The older one
// imports when its own journal is absent, and refuses to start beside a
// journal of a model it does not know, as this one would be; the newer one
// starts on its defaults then, after a warning. On a provisioned board the
// older one keeps every model's journal under the fixed name (fixed), the
// newer one under journal-soc-<id>-<its model>.bin.
static const struct { uint64_t model, previous; bool fixed; } replaces[] = {
	{UINT64_C(0x024B4C4250420204), UINT64_C(0x024B4C4250420203), false},
	{UINT64_C(0x024B4C4250420204), UINT64_C(0x024B4C4250420202), true},
	{UINT64_C(0x024B4C534B000104), UINT64_C(0x024B4C534B000103), false},
	{UINT64_C(0x024B4C534B000104), UINT64_C(0x024B4C534B000102), true},
};

// The journal the image of model previous opens on this board, beside this
// model's: journal-<previous>.bin, or on a provisioned board the fixed name
// (fixed) or journal-soc-<id>-<previous>.bin.
static bool previous_journal(const char *journal, uint64_t model, uint64_t previous, bool fixed, char *path,
			     size_t size)
{
	char directory[PATH_BYTES], name[PATH_BYTES];
	if (strlen(journal) >= sizeof directory) return false;
	if (fixed_name(journal,model,name,sizeof name)) {
		if (fixed) return snprintf(path,size,"%s",name) < (int)size;
		return snprintf(path,size,"%.*s-%" PRIX64 ".bin",(int)(strlen(name)-4),name,previous) < (int)size;
	}
	strcpy(directory,journal);
	return snprintf(path,size,"%s/journal-%" PRIX64 ".bin",dirname(directory),previous) < (int)size;
}

// Beside this model's journal, each previous image's must exist: an erased
// one, a blank state, where there is none, so a fallback to that image finds
// its own journal and never scans. Checked at every boot, also for a board
// whose journal an earlier image of this model made. An existing one is never
// touched. A failure is logged only: this model starts all the same.
static void keep_previous(const char *journal, uint64_t model, const struct model_update_target *t)
{
	for (size_t i=0; i<sizeof replaces/sizeof replaces[0]; ++i) {
		if (replaces[i].model != model) continue;
		char directory[PATH_BYTES], path[PATH_BYTES];
		struct stat st;
		if (!previous_journal(journal,model,replaces[i].previous,replaces[i].fixed,path,sizeof path)) continue;
		strcpy(directory,journal);
		const char *parent = dirname(directory);
		if (lstat(path,&st) == 0 || errno != ENOENT) continue;
		int dir = open(parent,O_RDONLY|O_DIRECTORY|O_CLOEXEC);
		int rc = dir < 0 ? -errno : 0;
		uint8_t *blank = rc == 0 ? malloc(NVM_JOURNAL_SIZE) : NULL;
		if (rc == 0 && blank == NULL) rc = -ENOMEM;
		if (rc == 0) {
			memset(blank,NVM_ERASED,NVM_JOURNAL_SIZE);
			rc = publish(path,blank,NVM_JOURNAL_SIZE,dir);
		}
		free(blank);
		if (dir >= 0) close(dir);
		if (t == NULL || rc == -EEXIST) continue;
		if (rc == 0) report(t,"saved state: %s created blank, for a fallback to model %016" PRIx64 "'s image",path,
				    replaces[i].previous);
		else report(t,"saved state: %s: %s; a fallback to model %016" PRIx64 "'s image may not start",path,
			    strerror(-rc),replaces[i].previous);
	}
}

int model_update_import(const char *journal, uint64_t model, const struct model_update_target *t)
{
	if (journal == NULL || model == MODEL_UPDATE_FROM) return 0;
	struct stat st;
	if (lstat(journal,&st) == 0) {
		keep_previous(journal,model,t);
		return 0;
	}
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
	// Another model's journal is newer than any 24-channel one still beside
	// it (...0101's stays in place when carried): carrying the 24-channel one
	// would bring older settings back, so neither is carried. Looked for
	// before keep_previous adds the previous model's blank journal.
	const bool others = rc == 0 && other_model_journals(parent,journal,model,t);
	keep_previous(journal,model,t);
	if (others) goto done;
	for (size_t i=0; rc == 0 && i<sizeof predecessors/sizeof predecessors[0]; ++i) {
		if (model == predecessors[i]) continue;
		if (snprintf(from,sizeof from,"%s/journal-%" PRIX64 ".bin",parent,predecessors[i]) >= (int)sizeof from) {
			rc=-ENAMETOOLONG;
			break;
		}
		rc=migrate(journal,from,predecessors[i],dir,t);
	}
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
