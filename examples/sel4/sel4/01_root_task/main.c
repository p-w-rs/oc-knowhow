/*
 * A minimal seL4 root task: the first and only user thread the kernel starts. It gets every capability in the system
 * (its CNode, TCB, VSpace, IRQ control, all untyped memory) and seL4_BootInfo describing them.
 *
 * It prints through musl's printf. musl makes every system call through one function pointer, __sysinfo; nothing
 * sets it in a bare sel4runtime program (sel4runtime puts the pointer in the aux vector, but only musl's __init_libc
 * reads it, and nobody calls that), so printf would jump to address 0. The constructor below sets it, as seL4_libs'
 * libsel4muslcsys does, and sel4_vsyscall implements the calls printf needs (writev/write → seL4_DebugPutChar).
 * Then it uses the kernel API directly: retype untyped memory into a notification, mint a badged copy, signal
 * through the copy and poll the original.
 */
#include <stdarg.h>
#include <stdio.h>
#include <sys/syscall.h>
#include <sys/uio.h>

#include <sel4/sel4.h>
#include <sel4runtime.h>

static void debug_write(const char *data, size_t len)
{
    for (size_t i = 0; i < len; i++) {
        seL4_DebugPutChar(data[i]);
    }
}

/* Replaces sel4runtime's weak default, which fails every system call. */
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
            debug_write(iov[i].iov_base, iov[i].iov_len);
            result += (long)iov[i].iov_len;
        }
    } else if (sysnum == SYS_write) {
        va_arg(ap, int);
        const char *data = va_arg(ap, const char *);
        size_t len = va_arg(ap, size_t);
        debug_write(data, len);
        result = (long)len;
    } else if (sysnum == SYS_ioctl) {
        result = 0; /* "is a terminal": keeps stdout line-buffered */
    }
    va_end(ap);
    return result;
}

/* sel4runtime runs constructors after it has set up TLS and the IPC buffer, before main. */
extern void *__sysinfo;
static void __attribute__((constructor)) route_musl_syscalls(void)
{
    __sysinfo = (void *)sel4_vsyscall;
}

int main(void)
{
    seL4_BootInfo *bi = sel4runtime_bootinfo();
    printf("root task: hello from user level on node %lu of %lu\n", (unsigned long)bi->nodeID,
           (unsigned long)bi->numNodes);

    seL4_Word ram = 0, devices = 0, largest = 0;
    seL4_CPtr largest_cap = seL4_CapNull;
    for (seL4_CPtr cap = bi->untyped.start; cap < bi->untyped.end; cap++) {
        seL4_UntypedDesc *u = &bi->untypedList[cap - bi->untyped.start];
        if (u->isDevice) {
            devices++;
            continue;
        }
        ram += (seL4_Word)1 << u->sizeBits;
        if (u->sizeBits > largest) {
            largest = u->sizeBits;
            largest_cap = cap;
        }
    }
    printf("root task: %lu untyped caps (%lu device), %lu KiB of RAM untyped, largest 2^%lu bytes\n",
           (unsigned long)(bi->untyped.end - bi->untyped.start), (unsigned long)devices,
           (unsigned long)(ram >> 10), (unsigned long)largest);
    printf("root task: CNode has 2^%lu slots, empty slots [%lu, %lu)\n",
           (unsigned long)bi->initThreadCNodeSizeBits, (unsigned long)bi->empty.start, (unsigned long)bi->empty.end);

    /* Retype: untyped memory → one notification object, its capability in the first empty slot. */
    seL4_CPtr ntfn = bi->empty.start, badged = bi->empty.start + 1;
    seL4_Error err = seL4_Untyped_Retype(largest_cap, seL4_NotificationObject, 0, seL4_CapInitThreadCNode, 0, 0,
                                         ntfn, 1);
    if (err != seL4_NoError) {
        printf("root task: Untyped_Retype failed: %d\n", err);
        return 1;
    }
    /* Mint: a copy of the capability carrying badge 0x2a (the badge is OR-ed into the notification word). */
    err = seL4_CNode_Mint(seL4_CapInitThreadCNode, badged, seL4_WordBits, seL4_CapInitThreadCNode, ntfn,
                          seL4_WordBits, seL4_AllRights, 0x2a);
    if (err != seL4_NoError) {
        printf("root task: CNode_Mint failed: %d\n", err);
        return 1;
    }
    seL4_Signal(badged);
    seL4_Word badge = 0;
    seL4_Poll(ntfn, &badge);
    printf("root task: signalled through the badged copy, polled badge 0x%lx\n", (unsigned long)badge);
    if (badge != 0x2a) {
        return 1;
    }
    printf("root task: OK\n");
    /* A root task has nowhere to return to: stop this thread. */
    seL4_TCB_Suspend(seL4_CapInitThreadTCB);
    return 0;
}
