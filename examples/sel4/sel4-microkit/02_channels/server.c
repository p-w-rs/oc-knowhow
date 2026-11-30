/*
 * The server: answers protected procedure calls (protected) and notifications (notified). Libmicrokit's event loop
 * waits on the PD's endpoint (the PD has one because a channel end towards it has pp="true"), with the PD's
 * notification bound to its thread: a PPC arrives with badge bit 63 set, a notification as the set of channel ids
 * that signalled (one bit each).
 */
#include <microkit.h>
#include <mk_ex.h>

#define LABEL_UPPERCASE 1
#define LABEL_HOW_MANY 2

/* Set by the Microkit tool from the system description (setvar_vaddr, setvar_id). A variable that is never
 * initialised lives in .bss, which the tool can patch as well: it loads every segment at its full memory size. */
char *shared;
seL4_Word client_channel;

static seL4_Word sent;

void init(void)
{
    mk_printf("server: init, shared memory at %p, the client is channel %lu here\n", shared, client_channel);
}

microkit_msginfo protected(microkit_channel ch, microkit_msginfo msginfo)
{
    MK_CHECK(ch == client_channel, "PPC on channel %u", ch);
    switch (microkit_msginfo_get_label(msginfo)) {
    case LABEL_UPPERCASE: {
        /* The arguments: message register 0 = length of the text in shared memory */
        seL4_Word length = microkit_mr_get(0), changed = 0;
        MK_CHECK(microkit_msginfo_get_count(msginfo) == 1 && length < 0x1000, "bad request");
        for (seL4_Word i = 0; i < length; i++) {
            if (shared[i] >= 'a' && shared[i] <= 'z') {
                shared[i] -= 'a' - 'A';
                changed++;
            }
        }
        microkit_mr_set(0, changed);
        return microkit_msginfo_new(0, 1);
    }
    case LABEL_HOW_MANY:
        microkit_mr_set(0, sent);
        return microkit_msginfo_new(0, 1);
    default:
        MK_CHECK(0, "unknown label %lu", (unsigned long)microkit_msginfo_get_label(msginfo));
    }
}

void notified(microkit_channel ch)
{
    MK_CHECK(ch == client_channel, "notification on channel %u", ch);
    /* Three signals in a row: the client (lower priority) only runs after this handler returns. */
    for (int i = 0; i < 3; i++) {
        microkit_notify(client_channel);
        sent++;
    }
}
