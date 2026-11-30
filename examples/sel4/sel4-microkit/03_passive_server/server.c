/*
 * A passive server: it does the same work for a protected procedure call and for a notification. Which scheduling
 * context pays for it is decided by the kernel, not by this code (see client.c).
 */
#include <microkit.h>
#include <mk_ex.h>

/* Set by the tool for a PD with passive="true"; libmicrokit defines it (src/main.c) but microkit.h does not declare
 * it. */
extern _Bool microkit_passive;

static void work(seL4_Word n)
{
    for (volatile seL4_Word i = 0; i < n; i++) {
    }
}

void init(void)
{
    MK_CHECK(microkit_passive, "the tool did not mark this PD passive");
    mk_printf("server: init runs on the server's own scheduling context; when it returns, libmicrokit asks the "
              "monitor to make the server passive\n");
}

microkit_msginfo protected(microkit_channel ch, microkit_msginfo msginfo)
{
    work(microkit_mr_get(0));
    return microkit_msginfo_new(0, 0);
}

void notified(microkit_channel ch)
{
    work(300000);
}
