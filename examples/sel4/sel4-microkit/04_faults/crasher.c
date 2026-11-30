/*
 * A root PD whose stack runs out: Microkit maps a PD's stack (stack_size, 8 KiB by default) with an unmapped page
 * below it, so the overflow is a VM fault. Root PDs have the monitor as fault handler: it prints the fault, the
 * registers and, for a fault just below the stack, "potential stack overflow"; the PD stays blocked for good.
 */
#include <microkit.h>
#include <mk_ex.h>

static volatile seL4_Word limit = ~(seL4_Word)0;

static seL4_Word recurse(seL4_Word depth)
{
    volatile char frame[256];
    frame[0] = (char)depth;
    if (depth < limit) {
        return recurse(depth + 1) + frame[0];
    }
    return 0;
}

void init(void)
{
    mk_printf("crasher: recursing until the stack runs out\n");
    recurse(1);
}

void notified(microkit_channel ch)
{
}
