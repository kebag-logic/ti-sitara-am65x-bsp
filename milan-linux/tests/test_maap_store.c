// SPDX-License-Identifier: Apache-2.0
#include "maap_store.h"
#include <assert.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

int main(void)
{
	char dir[] = "/tmp/maap-store-XXXXXX", path[256], file[270];
	assert(mkdtemp(dir));
	snprintf(path, sizeof path, "%s/journal", dir);
	snprintf(file, sizeof file, "%s.maap", path);
	struct maap_store s;
	uint64_t p, a = 0x91e0f0008b86, b = 0x91e0f0006ee0;
	assert(!maap_store_open(&s, path, 123, 456, 5, &p) && !p);
	maap_store_allocated(&s, a, 5);
	maap_store_close(&s);
	assert(!maap_store_open(&s, path, 123, 456, 5, &p) && p == a);
	maap_store_allocated(&s, b, 5);
	maap_store_close(&s);
	assert(!maap_store_open(&s, path, 123, 456, 5, &p) && p == b);
	int slot = s.log.durable_slot[0];
	maap_store_close(&s);
	// Simulated torn newest record: retain the previous durable allocation.
	int fd = open(file, O_RDWR); assert(fd >= 0);
	char zero = 0; assert(pwrite(fd, &zero, 1, slot * BINDING_LOG_SLOT) == 1); close(fd);
	assert(!maap_store_open(&s, path, 123, 456, 5, &p) && p == a); maap_store_close(&s);
	assert(!maap_store_open(&s, path, 123, 457, 5, &p) && !p); maap_store_close(&s);
	assert(!maap_store_open(&s, path, 124, 456, 5, &p) && !p); maap_store_close(&s);
	assert(!maap_store_open(&s, path, 123, 456, 6, &p) && !p); maap_store_close(&s);
	assert(!maap_store_open(&s, NULL, 123, 456, 5, &p) && !p); maap_store_close(&s);
	printf("PASS durable MAAP, torn slot, identity/count guards, disabled; fixture %s\n", dir);
}
