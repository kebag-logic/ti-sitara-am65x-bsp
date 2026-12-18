// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// syscall_trap.h - for the tests of milan-mediad -Z's loops: the kernel's own count of the system calls a thread makes
// (src/loop_prof.h counts them in the code). A seccomp filter on the calling thread, for good, traps every call but
// the ones allowed and those the trap itself and the thread's end need; each trapped call is counted, made to fail
// (ENOSYS) and its number kept.

#ifndef TEST_SYSCALL_TRAP_H
#define TEST_SYSCALL_TRAP_H

#include <assert.h>
#include <errno.h>
#include <linux/filter.h>
#include <linux/seccomp.h>
#include <signal.h>
#include <stddef.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/syscall.h>
#include <ucontext.h>
#include <unistd.h>

static __thread volatile unsigned trap_calls;   // calls trapped in this thread
static __thread volatile int trap_last;         // the last one's number

static void trap_hit(int sig, siginfo_t *si, void *ctx)
{
	(void)sig;
	trap_calls = trap_calls + 1u;
	trap_last = si->si_syscall;
	ucontext_t *u = ctx;
#if defined(__x86_64__)
	u->uc_mcontext.gregs[REG_RAX] = -ENOSYS;
#elif defined(__aarch64__)
	u->uc_mcontext.regs[0] = (unsigned long long)-ENOSYS;
#else
#error "syscall_trap.h: this architecture's return register"
#endif
}

// The calling thread, from here on: `n` calls allowed beside rt_sigreturn, exit and the thread's own teardown.
static inline void trap_syscalls(const int *allow, unsigned n)
{
	static const int always[] = {SYS_rt_sigreturn, SYS_exit, SYS_exit_group, SYS_rt_sigprocmask, SYS_madvise, SYS_munmap};
	const unsigned na = sizeof always / sizeof always[0];
	struct sock_filter f[64];
	unsigned k = 0;
	assert(n + na + 3u <= sizeof f / sizeof f[0]);
	f[k++] = (struct sock_filter)BPF_STMT(BPF_LD | BPF_W | BPF_ABS, offsetof(struct seccomp_data, nr));
	for (unsigned i = 0; i < n + na; ++i) {
		int nr = i < n ? allow[i] : always[i - n];
		f[k] = (struct sock_filter)BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, (unsigned)nr, (unsigned char)(n + na - i), 0);
		k++;
	}
	f[k++] = (struct sock_filter)BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_TRAP);
	f[k++] = (struct sock_filter)BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_ALLOW);
	struct sigaction sa;
	memset(&sa, 0, sizeof sa);
	sa.sa_sigaction = trap_hit;
	sa.sa_flags = SA_SIGINFO;
	assert(sigaction(SIGSYS, &sa, NULL) == 0);
	struct sock_fprog prog = {(unsigned short)k, f};
	assert(prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) == 0);
	assert(prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, &prog) == 0);
}

#endif // TEST_SYSCALL_TRAP_H
