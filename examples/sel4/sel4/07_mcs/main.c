/*
 * The MCS kernel: CPU time as a capability. A scheduling context (SchedContext) holds a budget and a period; a thread
 * runs only while its scheduling context has budget left. Priority decides who runs; the budget decides for how long.
 *   - shares: two spinning threads at the same priority with budgets of 4 ms and 12 ms every 20 ms get CPU time in
 *     the ratio 1:3 (seL4_SchedContext_Consumed) when their scheduling contexts have room for extra refills. The
 *     root task, at a lower priority, runs only in the gaps;
 *   - a passive server: once it waits in Recv its scheduling context is unbound. A Call then lends it the caller's
 *     scheduling context for the duration of the call, so the work is charged to the client; bound again, the same
 *     work is charged to the server's own;
 *   - a timeout fault: a thread whose budget runs out (budget < period) and that has a timeout endpoint is stopped, and
 *     its handler receives the scheduling context's badge and the time it consumed.
 * The root task's own scheduling context is in slot seL4_CapInitThreadSC (round robin, KernelBootThreadTimeSlice
 * ms); the SchedControl capabilities in bootinfo (one per core) configure new ones.
 * Every part depends on timer interrupts: the kernel programs the timer for the next budget expiry or replenishment
 * (MCS is tickless). On x86-64 it measures the TSC against the local APIC timer at boot ("Apic Khz …, TSC Mhz …,
 * ratio …"); a ratio of 0 means "use TSC-deadline mode". QEMU's emulated TSC runs at 1 GHz like its APIC timer when the
 * computer running QEMU is not x86-64, so the ratio comes out 0 and no timer interrupt ever arrives: x86_64-mcs runs
 * only on x86-64 computers (see the Makefile).
 */
#include <sel4_ex.h>

#ifndef CONFIG_KERNEL_MCS
#error "07_mcs needs the MCS kernel: CONFIG=aarch64-mcs, riscv64-mcs or x86_64-mcs"
#endif

static volatile seL4_Word spins[3];

static void spinner(ex_thread_t *self)
{
    volatile seL4_Word *count = &spins[self->arg];
    for (;;) {
        (*count)++;
    }
}

static seL4_Word consumed(seL4_CPtr sc)
{
    seL4_SchedContext_Consumed_t r = seL4_SchedContext_Consumed(sc);
    EX_CHECK(r.error == seL4_NoError, "SchedContext_Consumed: %s", ex_err_name(r.error));
    return (seL4_Word)r.consumed; /* microseconds since the previous query; the query resets it */
}

static seL4_CPtr server_ep, server_reply, ready;
#define WORK 300000

static void server(ex_thread_t *self)
{
    (void)self;
    seL4_Word badge;
    /* Signal "ready" and wait for the first call in one system call: when the root task runs again (priority 255,
     * woken by the signal), the server already waits in its Recv. */
    seL4_NBSendRecv(ready, seL4_MessageInfo_new(0, 0, 0, 0), server_ep, &badge, server_reply);
    for (;;) {
        seL4_Word n = seL4_GetMR(0);
        for (volatile seL4_Word i = 0; i < n; i++) {
        }
        seL4_SetMR(0, n);
        seL4_ReplyRecv(server_ep, seL4_MessageInfo_new(0, 0, 0, 1), &badge, server_reply);
    }
}

int main(void)
{
    ex_init("mcs");
    seL4_CPtr sched_control = ex_bi->schedcontrol.start; /* core 0 */
    printf("mcs: the root task's scheduling context is in slot %d; %lu SchedControl capability(ies) from slot %lu\n",
           (int)seL4_CapInitThreadSC, (unsigned long)(ex_bi->schedcontrol.end - ex_bi->schedcontrol.start),
           (unsigned long)sched_control);

    /* ---- Shares: budgets 4 ms and 12 ms every 20 ms at the same priority (200). The threads start without a
     * scheduling context, so they cannot run yet; the root task makes one for each, configures and binds it. */
    static ex_thread_t a, b;
    a.arg = 0;
    b.arg = 1;
    ex_thread_start(&a, spinner, 200, seL4_CapNull, 0, 0);
    ex_thread_start(&b, spinner, 200, seL4_CapNull, 0, 0);
    /* A scheduling context of 2^8 bytes holds the 2 refills every one has plus seL4_MaxExtraRefills(8) = 8 more. The
     * kernel stops a thread at the timer interrupt after its budget runs out and charges the overrun to the next
     * period; that, preemption and blocking split the budget into pieces, each replenished one period after it was
     * used. When the pieces do not fit, the kernel merges them by delaying one: with only 2 refills the thread then
     * gets less than budget/period. */
    a.sc = ex_alloc(seL4_SchedContextObject, 8);
    b.sc = ex_alloc(seL4_SchedContextObject, 8);
    EX_OK(seL4_SchedControl_ConfigureFlags(sched_control, a.sc, 4000, 20000, seL4_MaxExtraRefills(8), 0, 0));
    EX_OK(seL4_SchedControl_ConfigureFlags(sched_control, b.sc, 12000, 20000, seL4_MaxExtraRefills(8), 0, 0));
    EX_OK(seL4_SchedContext_Bind(a.sc, a.tcb));
    EX_OK(seL4_SchedContext_Bind(b.sc, b.tcb));
    /* Below them, the root task runs only while neither has budget left. The time the three consumed is the time
     * that passed: skip the first 2 periods (both threads start with a full budget), then measure 20. */
    EX_OK(seL4_TCB_SetPriority(seL4_CapInitThreadTCB, seL4_CapInitThreadTCB, 100));
    seL4_Word used_a = 0, used_b = 0, used_root = 0, spins_a = 0, spins_b = 0;
    for (int phase = 0; phase < 2; phase++) {
        seL4_Word until = (phase == 0 ? 2 : 20) * 20000;
        consumed(a.sc);
        consumed(b.sc);
        consumed(seL4_CapInitThreadSC);
        spins_a = spins[0];
        spins_b = spins[1];
        used_a = used_b = used_root = 0;
        while (used_a + used_b + used_root < until) {
            used_a += consumed(a.sc);
            used_b += consumed(b.sc);
            used_root += consumed(seL4_CapInitThreadSC);
        }
    }
    spins_a = spins[0] - spins_a;
    spins_b = spins[1] - spins_b;
    EX_OK(seL4_TCB_SetPriority(seL4_CapInitThreadTCB, seL4_CapInitThreadTCB, 255));
    EX_OK(seL4_TCB_Suspend(a.tcb));
    EX_OK(seL4_TCB_Suspend(b.tcb));
    seL4_Word ratio10 = used_b * 10 / used_a, spin10 = spins_b * 10 / spins_a;
    EX_CHECK(ratio10 >= 25 && ratio10 <= 35, "B/A consumed %lu/%lu", (unsigned long)used_b, (unsigned long)used_a);
    printf("mcs: shares over 20 periods: A (budget 4 ms every 20 ms) ran %lu us per period, B (12 ms) %lu us, the root "
           "task %lu us: B/A = %lu.%lu; their spin counts %lu.%lu : 1\n", (unsigned long)(used_a / 20),
           (unsigned long)(used_b / 20), (unsigned long)(used_root / 20), (unsigned long)(ratio10 / 10),
           (unsigned long)(ratio10 % 10), (unsigned long)(spin10 / 10), (unsigned long)(spin10 % 10));

    /* ---- A passive server */
    server_ep = ex_alloc(seL4_EndpointObject, 0);
    server_reply = ex_alloc(seL4_ReplyObject, 0);
    ready = ex_alloc(seL4_NotificationObject, 0);
    static ex_thread_t srv;
    ex_thread_start(&srv, server, 210, seL4_CapNull, 1000, 1000); /* round robin, 1 ms */
    seL4_Wait(ready, NULL);
    /* The server waits in Recv. Without a scheduling context it cannot run on its own any more. */
    EX_OK(seL4_SchedContext_Unbind(srv.sc));
    consumed(srv.sc);
    seL4_SetMR(0, WORK);
    seL4_Call(server_ep, seL4_MessageInfo_new(0, 0, 0, 1));
    EX_CHECK(seL4_GetMR(0) == WORK, "the passive server answered %lu", (unsigned long)seL4_GetMR(0));
    seL4_Word passive = consumed(srv.sc);
    EX_OK(seL4_SchedContext_Bind(srv.sc, srv.tcb));
    seL4_SetMR(0, WORK);
    seL4_Call(server_ep, seL4_MessageInfo_new(0, 0, 0, 1));
    EX_CHECK(seL4_GetMR(0) == WORK, "the bound server answered %lu", (unsigned long)seL4_GetMR(0));
    seL4_Word own = consumed(srv.sc);
    EX_CHECK(passive == 0 && own > 0, "server's scheduling context: %lu us passive, %lu us bound",
             (unsigned long)passive, (unsigned long)own);
    printf("mcs: passive server: the call ran on the caller's scheduling context (the server's own consumed %lu us); "
           "bound again, the same work consumed %lu us of its own\n", (unsigned long)passive, (unsigned long)own);

    /* ---- A timeout fault: budget 1 ms every 100 ms, badge 0x7, a timeout endpoint */
    seL4_CPtr timeout_ep = ex_alloc(seL4_EndpointObject, 0);
    seL4_CPtr timeout_reply = ex_alloc(seL4_ReplyObject, 0);
    static ex_thread_t t;
    t.arg = 2;
    ex_thread_start(&t, spinner, 200, seL4_CapNull, 0, 0); /* no scheduling context yet: it cannot run */
    seL4_CPtr sc = ex_alloc(seL4_SchedContextObject, seL4_MinSchedContextBits);
    EX_OK(seL4_SchedControl_ConfigureFlags(sched_control, sc, 1000, 100000, 0, 0x7, 0));
    EX_OK(seL4_TCB_SetTimeoutEndpoint(t.tcb, ex_mint(timeout_ep, seL4_AllRights, 0)));
    EX_OK(seL4_SchedContext_Bind(sc, t.tcb));
    seL4_Word used[2];
    for (int i = 0; i < 2; i++) {
        seL4_Word badge;
        seL4_MessageInfo_t info = seL4_Recv(timeout_ep, &badge, timeout_reply);
        seL4_Word label = seL4_MessageInfo_get_label(info);
        seL4_Word data = seL4_GetMR(seL4_Timeout_Data);
        used[i] = seL4_GetMR(seL4_Timeout_Consumed); /* since the previous query: one activation */
        EX_CHECK(label == seL4_Fault_Timeout && data == 0x7, "fault label %lu, data 0x%lx", (unsigned long)label,
                 (unsigned long)data);
        if (i == 0) {
            /* The budget, or a few microseconds less (the kernel programs the timer slightly early and counts a
             * remainder below its minimum budget as used up); more when the timer interrupt comes late, as it does
             * under emulation */
            EX_CHECK(used[0] >= 900 && used[0] <= 20000, "the first timeout fault reported %lu us",
                     (unsigned long)used[0]);
            printf("mcs: timeout fault 1: scheduling context badge 0x%lx, %lu us consumed of a 1000 us budget; "
                   "replied: it runs again when the budget is replenished\n", (unsigned long)data,
                   (unsigned long)used[0]);
            seL4_Send(timeout_reply, seL4_MessageInfo_new(0, 0, 0, 0)); /* label 0, no registers changed: resume */
        } else {
            /* What the first activation used beyond its budget was charged to the next period's refill (and given
             * back a period later), so the second one had less: together they used at least two budgets. */
            seL4_Word overrun = used[0] > 1000 ? used[0] - 1000 : 0;
            EX_CHECK(used[1] > 0 && used[0] + used[1] >= 1900, "the timeout faults reported %lu and %lu us",
                     (unsigned long)used[0], (unsigned long)used[1]);
            printf("mcs: timeout fault 2: %lu us consumed; the first overran its budget by %lu us, and the kernel "
                   "charged that to this period's refill\n", (unsigned long)used[1], (unsigned long)overrun);
        }
    }
    EX_OK(seL4_TCB_Suspend(t.tcb));

    printf("mcs: OK\n");
    ex_stop();
}
