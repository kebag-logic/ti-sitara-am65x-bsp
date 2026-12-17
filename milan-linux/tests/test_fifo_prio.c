// SPDX-License-Identifier: Apache-2.0
#define main mediad_main
#include "../src/milan_mediad.c"
#undef main
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

// milan-mediad's command line with -P v: the priority it takes, -1 when it is refused
static int take(const char *v)
{
	char copy[64];
	char *argv[] = { "milan-mediad", "-P", copy, NULL };

	optind = 0;
	opt.rt_priority = 55;
	snprintf(copy, sizeof(copy), "%s", v);
	return parse(3, argv) == 0 ? opt.rt_priority : -1;
}

// usage: test_fifo_prio tests/fifo-prio.txt
int main(int argc, char **argv)
{
	FILE *f;
	char line[128];
	char *bar;
	char *val;
	int nok = 0;
	int nno = 0;
	int bad = 0;
	int want;
	int got;

	assert(argc == 2);
	f = fopen(argv[1], "r");
	assert(f != NULL);
	while (fgets(line, sizeof(line), f) != NULL) {
		if (line[0] == '#' || line[0] == '\n') {
			continue;
		}
		assert(strncmp(line, "ok|", 3) == 0 || strncmp(line, "no|", 3) == 0);
		bar = strrchr(line, '|');
		assert(bar > line + 2);
		*bar = '\0';
		val = line + 3;
		if (line[0] == 'o') {
			nok++;
			want = atoi(val);
		} else {
			nno++;
			want = -1;
		}
		got = take(val);
		if (got != want) {
			printf("FAIL -P '%s': %d, want %d\n", val, got, want);
			bad++;
		}
	}
	fclose(f);
	got = take("");
	if (got != -1) {
		printf("FAIL -P '': %d, want %d\n", got, -1);
		bad++;
	}
	if (nok == 0 || nno == 0) {
		printf("FAIL the table has no ok or no line\n");
		bad++;
	}
	if (bad == 0) {
		printf("fifo priority: -P takes %d spellings, refuses %d and the empty one PASS\n", nok, nno);
		return 0;
	}
	return 1;
}