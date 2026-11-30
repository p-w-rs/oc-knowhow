/*
 * Greedy: the highest priority a protection domain can have, and it never blocks. It prints nothing: a line it started
 * could be continued only in its next slot, after other domains have printed.
 */
#include <microkit.h>

volatile seL4_Word *counter;

void init(void)
{
    for (;;) {
        (*counter)++;
    }
}

void notified(microkit_channel ch)
{
}
