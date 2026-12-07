// SPDX-License-Identifier: Apache-2.0
// The journal's port opened, closed and opened again, as the tests do, never
// initialises its lock or its drain's condition a second time: POSIX leaves
// initialising an initialised mutex or condition undefined. The pthread
// initialisers and destroyers are wrapped to see each object made.
#include "nvm_file.h"

#include <assert.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

#define TRACKED 16

static const void *live[TRACKED];       // objects initialised and not destroyed
static unsigned twice;                  // initialisations of a live object

static void made(const void *p)
{
	unsigned free_at = TRACKED;
	for (unsigned k = 0; k < TRACKED; ++k) {
		if (live[k] == p) {
			twice++;
			return;
		}
		if (live[k] == NULL && free_at == TRACKED) {
			free_at = k;
		}
	}
	assert(free_at < TRACKED);
	live[free_at] = p;
}

static void gone(const void *p)
{
	for (unsigned k = 0; k < TRACKED; ++k) {
		if (live[k] == p) {
			live[k] = NULL;
		}
	}
}

int __real_pthread_mutex_init(pthread_mutex_t *m, const pthread_mutexattr_t *a);
int __wrap_pthread_mutex_init(pthread_mutex_t *m, const pthread_mutexattr_t *a)
{
	made(m);
	return __real_pthread_mutex_init(m, a);
}

int __real_pthread_mutex_destroy(pthread_mutex_t *m);
int __wrap_pthread_mutex_destroy(pthread_mutex_t *m)
{
	gone(m);
	return __real_pthread_mutex_destroy(m);
}

int __real_pthread_cond_init(pthread_cond_t *c, const pthread_condattr_t *a);
int __wrap_pthread_cond_init(pthread_cond_t *c, const pthread_condattr_t *a)
{
	made(c);
	return __real_pthread_cond_init(c, a);
}

int __real_pthread_cond_destroy(pthread_cond_t *c);
int __wrap_pthread_cond_destroy(pthread_cond_t *c)
{
	gone(c);
	return __real_pthread_cond_destroy(c);
}

int main(void)
{
	char dir[] = "/tmp/test-nvm-reopen-XXXXXX", path[64];
	assert(mkdtemp(dir));
	snprintf(path, sizeof path, "%s/journal.bin", dir);
	for (unsigned k = 0; k < 3; ++k) {
		struct nvm_flash port;
		assert(nvm_file_open(path, &port) == 0);
		nvm_file_close();
	}
	printf("journal port opened and closed 3 times: %u initialisation(s) of a live mutex or condition\n", twice);
	assert(twice == 0);
	assert(unlink(path) == 0 && rmdir(dir) == 0);
	printf("PASS the port's lock and drain condition made once\n");
	return 0;
}
