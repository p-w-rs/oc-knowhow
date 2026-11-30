/*
 * Modest: priority 1, in its own domain. It reads greedy's counter in a loop. While modest runs, the counter does not
 * move (greedy's domain is not running); between two of modest's slots it jumps (greedy had its slot). Each jump
 * therefore marks the start of a new round of the schedule. Over 10 rounds modest compares how much time the two
 * scheduling contexts consumed (capabilities from <cspace>) with the slot lengths in domains.system.
 */
#include <microkit.h>
#include <mk_ex.h>

#define GREEDY_SC microkit_cspace_root_slot_to_cptr(1)
#define MODEST_SC microkit_cspace_root_slot_to_cptr(2)
#define ROUNDS 10

volatile seL4_Word *counter;

static seL4_Word consumed(seL4_CPtr sc)
{
    seL4_SchedContext_Consumed_t r = seL4_SchedContext_Consumed(sc);
    MK_CHECK(r.error == seL4_NoError, "SchedContext_Consumed: error %d", r.error);
    return (seL4_Word)r.consumed;
}

void init(void)
{
    seL4_Word last = *counter, reads = 0, jumps = 0, min_reads = ~(seL4_Word)0, min_jump = ~(seL4_Word)0;
    seL4_Word greedy_us = 0, modest_us = 0;
    while (jumps < ROUNDS + 2) {
        seL4_Word now = *counter;
        if (now == last) {
            reads++;
            continue;
        }
        /* A new slot of ours: the time both scheduling contexts used up to here is committed (the kernel charges
         * a scheduling context when another one takes over), so the queries below split cleanly into rounds. */
        jumps++;
        if (jumps == 2) {
            consumed(GREEDY_SC);
            consumed(MODEST_SC);
        } else if (jumps > 2) {
            min_reads = reads < min_reads ? reads : min_reads;
            min_jump = now - last < min_jump ? now - last : min_jump;
        }
        last = now;
        reads = 0;
    }
    greedy_us = consumed(GREEDY_SC) / ROUNDS;
    modest_us = consumed(MODEST_SC) / ROUNDS;
    mk_printf("modest: priority 1 in domain b, running although greedy (priority 254, domain a) never stops\n");
    mk_printf("modest: in each of %d rounds the counter stayed the same for at least %lu reads while I ran, and "
              "advanced by at least %lu between my slots\n", ROUNDS, min_reads, min_jump);
    mk_printf("modest: per round greedy's scheduling context consumed %lu us (domain a: 5000 us), mine %lu us "
              "(domain b: 3000 us)\n", greedy_us, modest_us);
    MK_CHECK(min_reads >= 1000 && min_jump >= 1000, "too few reads or increments per slot");
    /* A slot ends at the first timer interrupt after its time has run out, so emulated timers make slots longer; the
     * kernel does not carry such an overrun over to the next slot (updateTimestamp). */
    MK_CHECK(greedy_us >= 4500 && greedy_us <= 8000, "greedy: %lu us per round", greedy_us);
    MK_CHECK(modest_us >= 2700 && modest_us <= 6000, "modest: %lu us per round", modest_us);
    mk_printf("domains: OK\n");
}

void notified(microkit_channel ch)
{
}
