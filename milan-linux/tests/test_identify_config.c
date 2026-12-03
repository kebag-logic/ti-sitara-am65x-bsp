// SPDX-License-Identifier: Apache-2.0
// Parser boundaries keep the advertised uint32 microsecond interval representable.
#define _GNU_SOURCE
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include "entity_conf.h"
int main(int argc, char **argv)
{
    assert(argc == 2);
    FILE *source = fopen(argv[1], "r"); assert(source);
    char base[4096] = {0}, line[256];
    while (fgets(line, sizeof line, source))
        if (strncmp(line, "identify_timeout_s=", 19) != 0) {
            assert(strlen(base) + strlen(line) < sizeof base); strcat(base, line);
        }
    fclose(source);
    const char *cases[] = {"", "1", "30", "4294", "0", "4295", "-1", "-18446744073709551615", "18446744073709551616", "oops"};
    const unsigned expected[] = {30, 1, 30, 4294, 0, 0, 0, 0, 0, 0};
    char name[] = "/tmp/identify-config-XXXXXX";
    int fd = mkstemp(name); assert(fd >= 0); close(fd);
    for (unsigned i = 0; i < sizeof cases / sizeof cases[0]; ++i) {
        FILE *f = fopen(name, "w"); assert(f); fputs(base, f);
        if (*cases[i]) fprintf(f, "identify_timeout_s=%s\n", cases[i]);
        fclose(f);
        struct entity_conf cfg;
        int rc = entity_conf_load(&cfg, name);
        assert(expected[i] ? rc == 0 && cfg.identify_timeout_s == expected[i] : rc == -1);
    }
    printf("PASS: timeout config default, bounds and invalid values; fixture retained: %s\n", name);
    return 0;
}
