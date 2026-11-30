/*
 * Who pays for a passive server's work: the client calls the server twice and then notifies it, and after each step
 * asks the kernel how much time the server's own scheduling context has consumed (seL4_SchedContext_Consumed: the
 * time charged since the previous query, in microseconds).
 *   1st call: charged to the SERVER. The monitor bound the server's scheduling context to its notification only after
 *             the server had blocked waiting for its first event, so the thread still holds it. The kernel takes it
 *             back the next time the server blocks in a receive (maybeReturnSchedContext); a Call lends the caller's
 *             scheduling context only to a thread that has none (endpoint.c).
 *   2nd call: charged to the CLIENT: the server has no scheduling context now and runs on the caller's.
 *   notification: charged to the SERVER: a signal lends the notification's scheduling context to the waiting
 *             thread, which hands it back when it blocks again.
 */
#include <microkit.h>
#include <mk_ex.h>

#define SERVER 0
#define SERVER_SC microkit_cspace_root_slot_to_cptr(1)
#define CLIENT_SC microkit_cspace_root_slot_to_cptr(2)
#define WORK 300000

static seL4_Word consumed(seL4_CPtr sc)
{
    seL4_SchedContext_Consumed_t r = seL4_SchedContext_Consumed(sc);
    MK_CHECK(r.error == seL4_NoError, "SchedContext_Consumed: error %d", r.error);
    return (seL4_Word)r.consumed;
}

void init(void)
{
    consumed(SERVER_SC);
    seL4_Word server_time[3];
    for (int i = 0; i < 2; i++) {
        microkit_mr_set(0, WORK);
        microkit_ppcall(SERVER, microkit_msginfo_new(0, 1));
        server_time[i] = consumed(SERVER_SC);
    }
    /* The server has the higher priority: it runs at once and is done when microkit_notify returns. */
    microkit_notify(SERVER);
    server_time[2] = consumed(SERVER_SC);
    mk_printf("client: the server's own scheduling context consumed %lu us for the 1st call, %lu us for the 2nd and "
              "%lu us for the notification\n", server_time[0], server_time[1], server_time[2]);
    MK_CHECK(server_time[0] > 0, "the 1st call was not charged to the server");
    MK_CHECK(server_time[1] == 0, "the 2nd call was charged to the server");
    MK_CHECK(server_time[2] > 0, "the notification was not charged to the server");
    /* The client's own reading would lag: the kernel adds a scheduling context's time to its total (commits it) when
     * another scheduling context takes over, and the client's is the one running. */
    mk_printf("client: %lu us on the client's own scheduling context so far (committed time only)\n",
              consumed(CLIENT_SC));
    mk_printf("passive_server: OK\n");
}

void notified(microkit_channel ch)
{
}
