// SPDX-License-Identifier: Apache-2.0
// The cluster-names file tdm8-uac2.sh reads at gadget creation: its lines,
// the newest of several posts, the rename over the old file, a closed writer.
#include "../src/cluster_names.h"

#include <assert.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static uint8_t names[CLUSTER_NAMES_MAX][CLUSTER_NAME_BYTES];
static unsigned warnings;

static void say(int prio, const char *fmt, ...)
{
	(void)prio;
	(void)fmt;
	++warnings;
}

static void set(unsigned k, const char *s)
{
	memset(names[k], 0, CLUSTER_NAME_BYTES);
	memcpy(names[k], s, strnlen(s, CLUSTER_NAME_BYTES));
}

static char *slurp(const char *path)
{
	static char buf[CLUSTER_NAMES_MAX * (CLUSTER_NAME_BYTES + 1u) + 1u];
	FILE *f = fopen(path, "r");
	if (f == NULL) return NULL;
	size_t n = fread(buf, 1, sizeof buf - 1u, f);
	fclose(f);
	buf[n] = 0;
	return buf;
}

int main(void)
{
	static char out[CLUSTER_NAMES_MAX * (CLUSTER_NAME_BYTES + 1u)];

	// the defaults, in cluster order: 0..31 the inputs, 32..63 the outputs
	for (unsigned k = 0; k < 64u; ++k) {
		char s[CLUSTER_NAME_BYTES];
		snprintf(s, sizeof s, "AVB %s %02u", k < 32u ? "In" : "Out", k % 32u + 1u);
		set(k, s);
	}
	unsigned len = cluster_names_format(out, (const uint8_t (*)[CLUSTER_NAME_BYTES])names, 64u);
	unsigned lines = 0;
	for (unsigned i = 0; i < len; ++i) lines += out[i] == '\n';
	assert(lines == 64u);
	assert(strncmp(out, "AVB In 01\nAVB In 02\n", 20) == 0);
	assert(memmem(out, len, "\nAVB In 32\nAVB Out 01\n", 22) != NULL);
	assert(len >= 11u && memcmp(out + len - 11u, "AVB Out 32\n", 11) == 0);

	// a name of 64 octets has no terminator; a control character is a space;
	// a cleared name is an empty line (the script's default for that channel)
	memset(names[1], 'x', CLUSTER_NAME_BYTES);
	set(2, "Kick\nSnare\t1");
	set(3, "");
	len = cluster_names_format(out, (const uint8_t (*)[CLUSTER_NAME_BYTES])names, 5u);
	char want[200];
	int w = snprintf(want, sizeof want, "AVB In 01\n%.*s\nKick Snare 1\n\nAVB In 05\n", 64,
			 "xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx");
	assert(len == (unsigned)w && memcmp(out, want, len) == 0);
	puts("PASS format: 64 lines in cluster order, unterminated and control octets");

	// the writer: no start, no file; posts before close are written, the newest wins
	char dir[] = "/tmp/test_cluster_names.XXXXXX";
	assert(mkdtemp(dir) != NULL);
	char path[sizeof dir + 32], temp[sizeof dir + 40];
	snprintf(path, sizeof path, "%s/cluster-names", dir);
	snprintf(temp, sizeof temp, "%s.new", path);
	cluster_names_post((const uint8_t (*)[CLUSTER_NAME_BYTES])names, 64u);
	assert(access(path, F_OK) != 0);
	assert(cluster_names_close_within(10) == 0);

	FILE *old = fopen(path, "w");
	assert(old != NULL);
	fputs("stale\n", old);
	fclose(old);
	assert(cluster_names_start(path, say) == 0);
	set(1, "first");
	cluster_names_post((const uint8_t (*)[CLUSTER_NAME_BYTES])names, 64u);
	set(1, "Lead Vox");
	cluster_names_post((const uint8_t (*)[CLUSTER_NAME_BYTES])names, 64u);
	assert(cluster_names_close_within(2000) == 0);
	char *got = slurp(path);
	assert(got != NULL);
	assert(strncmp(got, "AVB In 01\nLead Vox\nKick Snare 1\n\nAVB In 05\n", 43) == 0);
	lines = 0;
	for (char *p = got; *p; ++p) lines += *p == '\n';
	assert(lines == 64u);
	assert(access(temp, F_OK) != 0);
	assert(warnings == 0u);
	puts("PASS writer: newest post replaces the old file whole, no temp left");

	// a directory it cannot write: a warning, the old file untouched
	char bad[sizeof dir + 32];
	snprintf(bad, sizeof bad, "%s/absent/cluster-names", dir);
	assert(cluster_names_start(bad, say) == 0);
	cluster_names_post((const uint8_t (*)[CLUSTER_NAME_BYTES])names, 64u);
	assert(cluster_names_close_within(2000) == 0);
	assert(warnings == 1u);
	assert(slurp(path) != NULL);
	puts("PASS writer: an unwritable path is a warning");

	unlink(path);
	rmdir(dir);
	return 0;
}
