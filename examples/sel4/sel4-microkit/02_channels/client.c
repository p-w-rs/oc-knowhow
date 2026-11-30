/*
 * The client: shares a page with the server, calls it (PPC) and exchanges notifications with it.
 *   - PPC: microkit_ppcall = seL4_Call on the channel's endpoint capability. The client blocks until the server's
 *     protected() returns; the arguments and results travel in message registers, bulk data in shared memory.
 *   - Notifications: microkit_notify = seL4_Signal. Each channel is one bit of the receiver's notification word, so
 *     signals that arrive before the receiver runs merge: three signals, one call of notified().
 */
#include <microkit.h>
#include <mk_ex.h>

#define LABEL_UPPERCASE 1
#define LABEL_HOW_MANY 2

char *shared;
seL4_Word server_channel;

static int notified_calls;

void init(void)
{
    mk_printf("client: init, shared memory at %p, the server is channel %lu here\n", shared, server_channel);
    const char text[] = "hello from the client";
    seL4_Word length = sizeof text - 1;
    for (seL4_Word i = 0; i < length; i++) {
        shared[i] = text[i];
    }
    microkit_mr_set(0, length);
    microkit_msginfo reply = microkit_ppcall(server_channel, microkit_msginfo_new(LABEL_UPPERCASE, 1));
    seL4_Word changed = microkit_mr_get(0);
    MK_CHECK(microkit_msginfo_get_count(reply) == 1 && changed == 18, "the server changed %lu letters", changed);
    for (seL4_Word i = 0; i < length; i++) {
        MK_CHECK(shared[i] == (text[i] >= 'a' && text[i] <= 'z' ? text[i] - ('a' - 'A') : text[i]),
                 "shared memory byte %lu is '%c'", i, shared[i]);
    }
    mk_printf("client: PPC returned: the server upper-cased %lu letters in the shared page in place: ", changed);
    for (seL4_Word i = 0; i < length; i++) {
        microkit_dbg_putc(shared[i]);
    }
    microkit_dbg_putc('\n');

    /* The server has the higher priority, so it runs as soon as it is signalled and sends its three notifications
     * before this call returns. They wait in the client's notification until the client waits for events. */
    microkit_notify(server_channel);
    mk_printf("client: signalled the server; init returns, the event loop takes the pending notification\n");
}

void notified(microkit_channel ch)
{
    notified_calls++;
    MK_CHECK(ch == server_channel, "notification on channel %u", ch);
    microkit_ppcall(server_channel, microkit_msginfo_new(LABEL_HOW_MANY, 0));
    seL4_Word sent = microkit_mr_get(0);
    MK_CHECK(sent == 3 && notified_calls == 1, "%lu notifications sent, notified() called %d times", sent,
             notified_calls);
    mk_printf("client: notified(%u) once for the %lu notifications the server sent: they share one bit of the "
              "notification word\n", ch, sent);
    mk_printf("channels: OK\n");
}
