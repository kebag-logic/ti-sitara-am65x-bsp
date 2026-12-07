#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0+
"""Compile the actual callback prefixes through their existing early returns.

Only ALSA work after the error/teardown handling is omitted. The kernel object
build checks that remainder. This fixture detects a missing/misplaced hook,
including ESHUTDOWN and disabled endpoints, without a USB device.
"""
from pathlib import Path
import subprocess
import sys

source, scratch = map(Path, sys.argv[1:3])
scratch.mkdir(parents=True, exist_ok=True)
s = source.read_text()
def prefix(name, end):
    start = s.index("static void " + name + "(")
    return s[start:s.index(end, start)] + "}\n"
helper = ""
if "static void uac_completion_note(" in s:
    helper = s[s.index("static void uac_completion_note("):s.index("static int uac_completions_show(")]
code = r'''#include "u_audio_diag.h"
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdio.h>
struct usb_ep { int unused; };
struct usb_request { void *context, *buf; int status, actual, length; };
struct snd_pcm_substream; struct snd_pcm_runtime; struct g_audio;
struct snd_uac_chip;
struct uac_rtd_params { struct snd_uac_chip *uac; bool ep_enabled, fb_ep_enabled; struct snd_pcm_substream *ss; };
struct uac_completion_diag { int lock; struct uac_diag_endpoint ep[3]; };
struct snd_uac_chip { struct uac_completion_diag *diag; struct g_audio *audio_dev; struct uac_rtd_params p_prm,c_prm; };
static unsigned clock_reads, freed;
static unsigned long long ktime_get_ns(void) { return ++clock_reads; }
#define spin_lock_irqsave(lock, flags) ((flags)=0)
#define spin_unlock_irqrestore(lock, flags) ((void)(flags))
#define pr_debug(...) ((void)0)
#define kfree(p) ((void)(p))
static void usb_ep_free_request(struct usb_ep *ep, struct usb_request *req) { (void)ep;(void)req; freed++; }
''' + helper + prefix("u_audio_iso_complete", "\tsubstream = prm->ss;") + prefix("u_audio_iso_fback_complete", "\tu_audio_set_fback_frequency(") + r'''
static struct uac_completion_diag diag;
int main(void)
{
    struct snd_uac_chip chip={.diag=&diag};
    chip.p_prm.uac=chip.c_prm.uac=&chip;
    struct usb_ep ep={0};
    struct usb_request req={.context=&chip.p_prm,.status=-ESHUTDOWN};
    u_audio_iso_complete(&ep,&req); // disabled endpoint still counted
    assert(freed==1 && diag.ep[0].error[ESHUTDOWN].count==1);
    chip.p_prm.ep_enabled=true;
    u_audio_iso_complete(&ep,&req); // enabled shutdown early return
    assert(diag.ep[0].error[ESHUTDOWN].count==2);
    req.context=&chip.c_prm;chip.c_prm.ep_enabled=true;req.status=-EXDEV;
    u_audio_iso_complete(&ep,&req);
    assert(diag.ep[1].error[EXDEV].count==1 && diag.ep[0].error[EXDEV].count==0);
    req.status=-ECONNRESET;
    u_audio_iso_fback_complete(&ep,&req);
    assert(diag.ep[2].error[ECONNRESET].count==1);
    unsigned reads=clock_reads;req.status=0;
    u_audio_iso_complete(&ep,&req);
    assert(clock_reads==reads); // successful packet pays no timestamp read
    puts("actual UAC callback prefixes: disabled/shutdown/data/feedback routing PASS");
}
'''
fixture=scratch/"hooks.c";fixture.write_text(code)
subprocess.run(["cc","-std=gnu11","-O2","-Wall","-Wextra","-Werror",
                "-Wno-unused-variable","-Wno-unused-function", "-I"+str(source.parent),
                str(fixture),"-o",str(scratch/"hooks")],check=True)
subprocess.run([str(scratch/"hooks")],check=True)
