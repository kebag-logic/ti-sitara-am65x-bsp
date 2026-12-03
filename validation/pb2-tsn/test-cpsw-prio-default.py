#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Compile the actual CPSW default classifier against a recording register stub.

Usage: test-cpsw-prio-default.py /path/to/patched/linux
Requires a host C compiler. No board, kernel loading, or network access.
The source must have the BSP ethcap patches applied, including 0013.
"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

source = (Path(sys.argv[1]) / "drivers/net/ethernet/ti/cpsw_ale.c").read_text()
start = source.index("void cpsw_ale_classifier_setup_default(")
end = source.index("EXPORT_SYMBOL_GPL(cpsw_ale_classifier_setup_default)", start)
function = source[start:end]
stub = r"""
#include <assert.h>
#include <stdio.h>
enum { POL_PRI_VAL, POL_PRI_MEN };
struct cpsw_ale { int fields[2]; };
static int flow[8], match[8], enabled[8], selected;
static void cpsw_ale_policer_reset(struct cpsw_ale *a) {
    (void)a;
    for (int i = 0; i < 8; ++i) flow[i] = match[i] = enabled[i] = -1;
}
static void cpsw_ale_policer_read_idx(struct cpsw_ale *a, int i) {
    (void)a; selected = i;
}
static void regmap_field_write(int field, int value) {
    if (field == POL_PRI_VAL) match[selected] = value;
    else if (field == POL_PRI_MEN) enabled[selected] = value;
    else assert(0);
}
static void cpsw_ale_policer_write_idx(struct cpsw_ale *a, int i) {
    (void)a; assert(selected == i);
}
static void cpsw_ale_policer_thread_idx_enable(struct cpsw_ale *a,
                                              int i, int thread, int enable) {
    (void)a; assert(enable == 1); flow[i] = thread;
}
"""
main = r"""
int main(void) {
    struct cpsw_ale ale = { .fields = {POL_PRI_VAL, POL_PRI_MEN} };
    int failures = 0;
    for (int n = 1; n <= 8; ++n) {
        cpsw_ale_classifier_setup_default(&ale, n);
        for (int pcp = 0; pcp < 8; ++pcp) {
            if (flow[pcp] != (n > 1 ? 1 : 0) ||
                match[pcp] != pcp || enabled[pcp] != 1) {
                fprintf(stderr, "FAIL channels=%d PCP=%d flow=%d\n", n, pcp, flow[pcp]);
                failures++;
            }
        }
    }
    printf("CPSW fallback: %s (%d failures, 64 register cases)\n",
           failures ? "FAIL" : "PASS", failures);
    return failures != 0;
}
"""
with tempfile.TemporaryDirectory(prefix="cpsw-prio-default-") as tmp:
    c, exe = Path(tmp) / "test.c", Path(tmp) / "test"
    c.write_text(stub + function + main)
    subprocess.run([os.environ.get("CC", "cc"), "-std=c11", "-Wall", "-Wextra",
                    "-Werror", str(c), "-o", str(exe)], check=True)
    sys.exit(subprocess.run([str(exe)]).returncode)
