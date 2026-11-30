/*
 * Shared by the seL4 kernel-API examples (examples/sel4/sel4/0N_*): the plumbing a root task needs before it can
 * show anything, kept in one place so each example's main.c is about its topic. Plain libsel4 + sel4runtime, no
 * seL4_libs; AArch64, RISC-V 64 and x86-64, classic and MCS kernels. 01_root_task shows the first two parts inline.
 *
 *   1. printf: musl makes system calls through the pointer __sysinfo; route write/writev to seL4_DebugPutChar.
 *   2. Allocation: retype kernel objects one at a time from the largest RAM untyped into the next empty slot of
 *      the root CNode (a bump allocator: nothing is ever freed).
 *   3. Mapping: map a frame into the root VSpace, creating the missing paging structures on the way
 *      (seL4_FailedLookup + seL4_MappingFailedLookupLevel() say which level is missing).
 *   4. Threads: TCB + stack + IPC buffer + TLS (+ a scheduling context on MCS), sharing the root task's CSpace and
 *      VSpace, started at a C function that takes one word.
 */
#pragma once

#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <sys/syscall.h>
#include <sys/uio.h>

#include <sel4/sel4.h>
#include <sel4/sel4_arch/mapping.h> /* seL4_MappingFailedLookupLevel() */
#include <sel4runtime.h>

/* ------------------------------------------------------------------ 1. printf through seL4_DebugPutChar */

static inline void ex_debug_write(const char *data, size_t len)
{
    for (size_t i = 0; i < len; i++) {
        seL4_DebugPutChar(data[i]);
    }
}

long sel4_vsyscall(long sysnum, ...)
{
    va_list ap;
    va_start(ap, sysnum);
    long result = -38; /* -ENOSYS */
    if (sysnum == SYS_writev) {
        va_arg(ap, int);
        const struct iovec *iov = va_arg(ap, const struct iovec *);
        int count = va_arg(ap, int);
        result = 0;
        for (int i = 0; i < count; i++) {
            ex_debug_write(iov[i].iov_base, iov[i].iov_len);
            result += (long)iov[i].iov_len;
        }
    } else if (sysnum == SYS_write) {
        va_arg(ap, int);
        const char *data = va_arg(ap, const char *);
        size_t len = va_arg(ap, size_t);
        ex_debug_write(data, len);
        result = (long)len;
    } else if (sysnum == SYS_ioctl) {
        result = 0; /* "is a terminal": stdout stays line-buffered */
    }
    va_end(ap);
    return result;
}

extern void *__sysinfo;
static void __attribute__((constructor)) ex_route_musl_syscalls(void)
{
    __sysinfo = (void *)sel4_vsyscall;
}

/* Every example ends with "<name>: OK"; a failed check prints "<name>: FAILED: …" (the run fails on that text). */
static const char *ex_name = "example";

static inline const char *ex_err_name(seL4_Error err)
{
    static const char *const names[] = {
        "seL4_NoError", "seL4_InvalidArgument", "seL4_InvalidCapability", "seL4_IllegalOperation",
        "seL4_RangeError", "seL4_AlignmentError", "seL4_FailedLookup", "seL4_TruncatedMessage",
        "seL4_DeleteFirst", "seL4_RevokeFirst", "seL4_NotEnoughMemory",
    };
    return (unsigned)err < sizeof(names) / sizeof(names[0]) ? names[err] : "(unknown error)";
}

static inline void __attribute__((noreturn)) ex_stop(void)
{
    /* A root task has nowhere to return to: stop the thread (the kernel then idles). */
    seL4_TCB_Suspend(seL4_CapInitThreadTCB);
    for (;;) {
    }
}

#define EX_CHECK(cond, ...) do { \
        if (!(cond)) { \
            printf("%s: FAILED: ", ex_name); \
            printf(__VA_ARGS__); \
            printf(" (%s:%d)\n", __FILE__, __LINE__); \
            ex_stop(); \
        } \
    } while (0)
#define EX_OK(call) do { \
        seL4_Error ex_err_ = (call); \
        EX_CHECK(ex_err_ == seL4_NoError, "%s returned %s", #call, ex_err_name(ex_err_)); \
    } while (0)

/* ------------------------------------------------------------------ 2. allocation */

static seL4_BootInfo *ex_bi;
static seL4_CPtr ex_untyped;   /* the largest RAM untyped */
static seL4_CPtr ex_next_slot; /* next free slot of the root CNode */

static inline void ex_init(const char *name)
{
    ex_name = name;
    ex_bi = sel4runtime_bootinfo();
    seL4_Word largest = 0;
    for (seL4_CPtr cap = ex_bi->untyped.start; cap < ex_bi->untyped.end; cap++) {
        seL4_UntypedDesc *u = &ex_bi->untypedList[cap - ex_bi->untyped.start];
        if (!u->isDevice && u->sizeBits > largest) {
            largest = u->sizeBits;
            ex_untyped = cap;
        }
    }
    ex_next_slot = ex_bi->empty.start;
}

/* An empty slot (for Mint, Copy, receiving a capability, …). */
static inline seL4_CPtr ex_slot(void)
{
    EX_CHECK(ex_next_slot < ex_bi->empty.end, "root CNode full");
    return ex_next_slot++;
}

/* One kernel object. size_bits matters only for objects of variable size (CNode: number of slots as a power of
 * two; Untyped and scheduling context: bytes as a power of two); 0 otherwise. */
static inline seL4_CPtr ex_alloc(seL4_Word type, seL4_Word size_bits)
{
    seL4_CPtr slot = ex_slot();
    EX_OK(seL4_Untyped_Retype(ex_untyped, type, size_bits, seL4_CapInitThreadCNode, 0, 0, slot, 1));
    return slot;
}

/* A copy of a capability with a badge (endpoints, notifications) and possibly fewer rights. */
static inline seL4_CPtr ex_mint(seL4_CPtr cap, seL4_CapRights_t rights, seL4_Word badge)
{
    seL4_CPtr slot = ex_slot();
    EX_OK(seL4_CNode_Mint(seL4_CapInitThreadCNode, slot, seL4_WordBits, seL4_CapInitThreadCNode, cap, seL4_WordBits,
                          rights, badge));
    return slot;
}

/* ------------------------------------------------------------------ 3. mapping */

#if defined(CONFIG_ARCH_AARCH64)
#define EX_FRAME_OBJECT seL4_ARM_SmallPageObject
#elif defined(CONFIG_ARCH_RISCV)
#define EX_FRAME_OBJECT seL4_RISCV_4K_Page
#elif defined(CONFIG_ARCH_X86_64)
#define EX_FRAME_OBJECT seL4_X86_4K
#endif

static inline seL4_Error ex_page_map(seL4_CPtr frame, seL4_Word vaddr, seL4_CapRights_t rights)
{
#if defined(CONFIG_ARCH_AARCH64)
    return seL4_ARM_Page_Map(frame, seL4_CapInitThreadVSpace, vaddr, rights, seL4_ARM_Default_VMAttributes);
#elif defined(CONFIG_ARCH_RISCV)
    return seL4_RISCV_Page_Map(frame, seL4_CapInitThreadVSpace, vaddr, rights, seL4_RISCV_Default_VMAttributes);
#elif defined(CONFIG_ARCH_X86_64)
    return seL4_X86_Page_Map(frame, seL4_CapInitThreadVSpace, vaddr, rights, seL4_X86_Default_VMAttributes);
#endif
}

/* Creates and maps the paging structure that the last failed mapping at vaddr was missing. AArch64 (since seL4
 * 13.0.0) and RISC-V use one page-table object for every level; x86-64 has a different object per level. */
static inline seL4_Error ex_map_missing_level(seL4_Word vaddr)
{
    seL4_Word level = seL4_MappingFailedLookupLevel(); /* bits of the address still to translate */
#if defined(CONFIG_ARCH_AARCH64)
    (void)level;
    return seL4_ARM_PageTable_Map(ex_alloc(seL4_ARM_PageTableObject, 0), seL4_CapInitThreadVSpace, vaddr,
                                  seL4_ARM_Default_VMAttributes);
#elif defined(CONFIG_ARCH_RISCV)
    (void)level;
    return seL4_RISCV_PageTable_Map(ex_alloc(seL4_RISCV_PageTableObject, 0), seL4_CapInitThreadVSpace, vaddr,
                                    seL4_RISCV_Default_VMAttributes);
#elif defined(CONFIG_ARCH_X86_64)
    switch (level) {
    case SEL4_MAPPING_LOOKUP_NO_PDPT:
        return seL4_X86_PDPT_Map(ex_alloc(seL4_X86_PDPTObject, 0), seL4_CapInitThreadVSpace, vaddr,
                                 seL4_X86_Default_VMAttributes);
    case SEL4_MAPPING_LOOKUP_NO_PD:
        return seL4_X86_PageDirectory_Map(ex_alloc(seL4_X86_PageDirectoryObject, 0), seL4_CapInitThreadVSpace, vaddr,
                                          seL4_X86_Default_VMAttributes);
    default:
        return seL4_X86_PageTable_Map(ex_alloc(seL4_X86_PageTableObject, 0), seL4_CapInitThreadVSpace, vaddr,
                                      seL4_X86_Default_VMAttributes);
    }
#endif
}

/* Maps a frame at vaddr in the root VSpace, adding paging structures until the mapping succeeds. */
static inline void ex_map(seL4_CPtr frame, seL4_Word vaddr, seL4_CapRights_t rights)
{
    for (int levels = 0;; levels++) {
        seL4_Error err = ex_page_map(frame, vaddr, rights);
        if (err != seL4_FailedLookup) {
            EX_CHECK(err == seL4_NoError, "mapping a frame at 0x%lx: error %d", (unsigned long)vaddr, (int)err);
            return;
        }
        EX_CHECK(levels < 4, "no progress mapping 0x%lx", (unsigned long)vaddr);
        EX_OK(ex_map_missing_level(vaddr));
    }
}

/* Free virtual addresses for the helper's own mappings (thread IPC buffers): above the root task's image, far
 * below the end of the user address space on every architecture. */
static seL4_Word ex_next_vaddr = 0x10000000;

/* A new 4 KiB frame, mapped read-write at a fresh address; returns the address and (optionally) the frame cap. */
static inline void *ex_new_page(seL4_CPtr *frame_out)
{
    seL4_CPtr frame = ex_alloc(EX_FRAME_OBJECT, 0);
    seL4_Word vaddr = ex_next_vaddr;
    ex_next_vaddr += 1 << seL4_PageBits;
    ex_map(frame, vaddr, seL4_ReadWrite);
    if (frame_out) {
        *frame_out = frame;
    }
    return (void *)vaddr;
}

/* ------------------------------------------------------------------ 4. threads */

#define EX_MAX_THREADS 4
#define EX_STACK_SIZE 16384
#define EX_TLS_SIZE 1024

typedef struct {
    seL4_CPtr tcb;
    seL4_CPtr sc;       /* MCS: its scheduling context (seL4_CapNull for a passive thread) */
    seL4_IPCBuffer *ipc_buffer;
    seL4_Word arg;
} ex_thread_t;

static char ex_stacks[EX_MAX_THREADS][EX_STACK_SIZE] __attribute__((aligned(16)));
static char ex_tls[EX_MAX_THREADS][EX_TLS_SIZE] __attribute__((aligned(16)));
static int ex_threads;

/* Creates a thread running entry(t) at priority prio in the root task's CSpace and VSpace, and starts it.
 * fault_ep: where its faults go (seL4_CapNull: none, the kernel reports them and stops the thread). On the classic
 * kernel it is a CPtr the kernel looks up in the thread's CSpace when a fault happens; on MCS the capability is
 * copied into the TCB now. MCS: budget_us/period_us configure its scheduling context (budget = period: round
 * robin; budget 0: no scheduling context, the thread cannot run until one is bound or donated to it).
 * Threads created here must not call printf: musl's stdio belongs to the root task's thread (no locking set up);
 * they report back through IPC or shared variables. */
static inline void ex_thread_start(ex_thread_t *t, void (*entry)(ex_thread_t *), seL4_Word prio, seL4_CPtr fault_ep,
                            seL4_Word budget_us, seL4_Word period_us)
{
    EX_CHECK(ex_threads < EX_MAX_THREADS, "too many threads");
    int n = ex_threads++;
    seL4_CPtr ipc_frame;
    t->tcb = ex_alloc(seL4_TCBObject, 0);
    t->ipc_buffer = ex_new_page(&ipc_frame);
    t->sc = seL4_CapNull;
#ifdef CONFIG_KERNEL_MCS
    EX_OK(seL4_TCB_Configure(t->tcb, seL4_CapInitThreadCNode, 0, seL4_CapInitThreadVSpace, 0,
                             (seL4_Word)t->ipc_buffer, ipc_frame));
    if (budget_us) {
        t->sc = ex_alloc(seL4_SchedContextObject, seL4_MinSchedContextBits);
        EX_OK(seL4_SchedControl_ConfigureFlags(ex_bi->schedcontrol.start, t->sc, budget_us, period_us, 0, 0, 0));
    }
    EX_OK(seL4_TCB_SetSchedParams(t->tcb, seL4_CapInitThreadTCB, prio, prio, t->sc, fault_ep));
#else
    (void)budget_us;
    (void)period_us;
    EX_OK(seL4_TCB_Configure(t->tcb, fault_ep, seL4_CapInitThreadCNode, 0, seL4_CapInitThreadVSpace, 0,
                             (seL4_Word)t->ipc_buffer, ipc_frame));
    EX_OK(seL4_TCB_SetPriority(t->tcb, seL4_CapInitThreadTCB, prio));
#endif
    seL4_UserContext regs = {0};
    seL4_Word sp = (seL4_Word)&ex_stacks[n][EX_STACK_SIZE];
#if defined(CONFIG_ARCH_AARCH64)
    regs.pc = (seL4_Word)entry;
    regs.sp = sp;
    regs.x0 = (seL4_Word)t;
#elif defined(CONFIG_ARCH_RISCV)
    regs.pc = (seL4_Word)entry;
    regs.sp = sp;
    regs.a0 = (seL4_Word)t;
    __asm__ volatile("mv %0, gp" : "=r"(regs.gp)); /* the global pointer the linker may relax accesses against */
#elif defined(CONFIG_ARCH_X86_64)
    regs.rip = (seL4_Word)entry;
    regs.rsp = sp - sizeof(seL4_Word); /* as if a call had pushed a return address: keeps the ABI's 16-byte alignment */
    regs.rdi = (seL4_Word)t;
#endif
    /* All of seL4_UserContext, the TLS register (tpidr_el0, tp, fs_base) included: write the registers first without
     * starting the thread, then set the TLS base, then start it. */
    EX_OK(seL4_TCB_WriteRegisters(t->tcb, 0, 0, sizeof(regs) / sizeof(seL4_Word), &regs));
    /* TLS: libsel4 finds the IPC buffer through the thread-local __sel4_ipc_buffer (seL4_GetMR, seL4_Call, …). */
    EX_CHECK(sel4runtime_get_tls_size() <= EX_TLS_SIZE, "TLS needs %lu bytes", (unsigned long)sel4runtime_get_tls_size());
    seL4_Word tls_base = sel4runtime_write_tls_image(ex_tls[n]);
    sel4runtime_set_tls_variable(tls_base, __sel4_ipc_buffer, t->ipc_buffer);
    EX_OK(seL4_TCB_SetTLSBase(t->tcb, tls_base));
    EX_OK(seL4_TCB_Resume(t->tcb));
}

/* For a thread's last statement: it cannot return (there is nothing to return to). */
static inline void __attribute__((noreturn)) ex_thread_exit(ex_thread_t *self)
{
    seL4_TCB_Suspend(self->tcb);
    for (;;) {
    }
}
