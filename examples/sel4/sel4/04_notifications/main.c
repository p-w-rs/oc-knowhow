/*
 * Notifications: a word of signal bits per notification object.
 *   - Signal ORs the badge of the capability used into the word; Wait (blocking) or Poll (not blocking) returns
 *     the word and clears it. Signals coalesce: three signals with the same badge arrive as one bit;
 *   - a thread blocked in Wait is woken by a Signal from a lower-priority thread;
 *   - a notification bound to a thread (TCB_BindNotification) also wakes that thread while it waits for a message
 *     on an endpoint: one Recv waits for both. Only the badge says which one woke it (the kernel does not set the
 *     message info for a signal), so endpoint badges and notification badges must not share bits;
 *   - a thread has at most one bound notification.
 * The root task runs at priority 255, the helper threads below it: they run only while the root task is blocked.
 */
#include <sel4_ex.h>

#define EP_FLAG ((seL4_Word)1 << (seL4_WordBits - 1)) /* endpoint badges carry the top bit, signals never do */

static seL4_CPtr ntfn, bell_cap, server_ep, server_ntfn;
static volatile seL4_Word signaller_ran;
#ifdef CONFIG_KERNEL_MCS
static seL4_CPtr reply_obj;
#endif

/* Runs only once the root task blocks; signals once and stops. */
static void signaller(ex_thread_t *self)
{
    signaller_ran = 1;
    seL4_Signal(bell_cap);
    ex_thread_exit(self);
}

/* Waits on its endpoint; with its bound notification, signals end the same Recv. Answers a Call with the signal
 * bits it has collected so far. */
static void server(ex_thread_t *self)
{
    (void)self;
    seL4_Word badge, collected = 0, messages = 0;
    for (;;) {
#ifdef CONFIG_KERNEL_MCS
        seL4_Recv(server_ep, &badge, reply_obj);
#else
        seL4_Recv(server_ep, &badge);
#endif
        if (badge & EP_FLAG) {
            messages++;
            seL4_SetMR(0, collected);
            seL4_SetMR(1, messages);
#ifdef CONFIG_KERNEL_MCS
            seL4_Send(reply_obj, seL4_MessageInfo_new(0, 0, 0, 2));
#else
            seL4_Reply(seL4_MessageInfo_new(0, 0, 0, 2));
#endif
        } else {
            collected |= badge; /* woken by the bound notification: the badge is the signal word */
        }
    }
}

int main(void)
{
    ex_init("notifications");
    ntfn = ex_alloc(seL4_NotificationObject, 0);
    seL4_CPtr s1 = ex_mint(ntfn, seL4_CanWrite, 0x1), s2 = ex_mint(ntfn, seL4_CanWrite, 0x2);
    seL4_CPtr s4 = ex_mint(ntfn, seL4_CanWrite, 0x4);
    seL4_Word word;

    /* ---- Signals OR into the word; Poll reads and clears it */
    seL4_Signal(s1);
    seL4_Signal(s2);
    seL4_Signal(s4);
    seL4_Poll(ntfn, &word);
    EX_CHECK(word == 0x7, "word 0x%lx after signals 0x1, 0x2, 0x4", (unsigned long)word);
    printf("notifications: Signal with badges 0x1, 0x2 and 0x4, then Poll: 0x%lx\n", (unsigned long)word);
    seL4_Poll(ntfn, &word);
    EX_CHECK(word == 0, "Poll on an empty notification gave 0x%lx", (unsigned long)word);
    seL4_Signal(s2);
    seL4_Signal(s2);
    seL4_Signal(s2);
    seL4_Poll(ntfn, &word);
    EX_CHECK(word == 0x2, "three signals 0x2 gave 0x%lx", (unsigned long)word);
    printf("notifications: Poll again: 0 (did not block); three Signals with badge 0x2: one bit, 0x%lx — "
           "notifications do not count\n", (unsigned long)word);

    /* ---- Wait blocks until a signal arrives: here from a thread of lower priority */
    bell_cap = ex_mint(ntfn, seL4_CanWrite, 0x8);
    static ex_thread_t sig;
    ex_thread_start(&sig, signaller, 100, seL4_CapNull, 10000, 10000);
    EX_CHECK(!signaller_ran, "the lower-priority thread ran before the root task blocked");
    seL4_Wait(ntfn, &word);
    EX_CHECK(signaller_ran && word == 0x8, "woke with 0x%lx (signaller ran: %lu)", (unsigned long)word,
             (unsigned long)signaller_ran);
    printf("notifications: Wait blocked the root task (priority 255); the signaller (priority 100) ran and "
           "signalled 0x%lx\n", (unsigned long)word);

    /* ---- A bound notification wakes a thread waiting on an endpoint */
    server_ep = ex_alloc(seL4_EndpointObject, 0);
    server_ntfn = ex_alloc(seL4_NotificationObject, 0);
#ifdef CONFIG_KERNEL_MCS
    reply_obj = ex_alloc(seL4_ReplyObject, 0);
#endif
    static ex_thread_t srv;
    ex_thread_start(&srv, server, 200, seL4_CapNull, 10000, 10000);
    EX_OK(seL4_TCB_BindNotification(srv.tcb, server_ntfn));
    seL4_Error err = seL4_TCB_BindNotification(srv.tcb, ntfn);
    EX_CHECK(err == seL4_IllegalOperation, "binding a second notification gave %s", ex_err_name(err));
    printf("notifications: bound a notification to the server; binding a second one: %s\n", ex_err_name(err));

    seL4_CPtr ask = ex_mint(server_ep, seL4_AllRights, EP_FLAG | 0x1);
    seL4_CPtr ring_a = ex_mint(server_ntfn, seL4_CanWrite, 0x10), ring_b = ex_mint(server_ntfn, seL4_CanWrite, 0x20);
    seL4_Signal(ring_a);
    seL4_Signal(ring_b);
    /* The root task blocks in Call: the server runs, its Recv returns the signal word (0x30), it loops, receives
     * the Call and answers with what it collected. */
    seL4_Call(ask, seL4_MessageInfo_new(0, 0, 0, 0));
    seL4_Word collected = seL4_GetMR(0), messages = seL4_GetMR(1);
    EX_CHECK(collected == 0x30 && messages == 1, "server collected 0x%lx in %lu messages", (unsigned long)collected,
             (unsigned long)messages);
    printf("notifications: signalled 0x10 and 0x20 to the bound notification, then called the server: it had "
           "collected 0x%lx while waiting on its endpoint\n", (unsigned long)collected);

    printf("notifications: OK\n");
    ex_stop();
}
