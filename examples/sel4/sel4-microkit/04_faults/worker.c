/*
 * The worker faults on purpose, three ways, and reports where its stack is each time it starts.
 * microkit_pd_restart sets only the program counter and resumes the thread: memory is not reset (this file's
 * variables keep their values) and neither is the stack pointer, so every restart begins where the previous run's
 * stack ended and init() runs a little lower each time. The faulting accesses are written directly in init(): x86-64's
 * _start is "call main", which keeps the ABI's stack alignment only if the restart happens inside a function body.
 */
#include <microkit.h>
#include <mk_ex.h>

#define UNMAPPED ((volatile seL4_Word *)0x10000000) /* nothing is mapped there */

seL4_Word *read_only; /* setvar_vaddr: a page mapped read-only */

static seL4_Word starts, first_stack;

void init(void)
{
    volatile seL4_Word local = 0;
    seL4_Word stack = (seL4_Word)&local;
    if (++starts == 1) {
        first_stack = stack;
    }
    mk_printf("worker: start %lu, a local variable at 0x%lx (%lu bytes below the first start)\n", starts, stack,
              first_stack - stack);
    if (starts == 1) {
        /* An undefined instruction of a known length: the supervisor moves the program counter past it */
#if defined(CONFIG_ARCH_AARCH64)
        __asm__ volatile("udf #0");
#elif defined(CONFIG_ARCH_RISCV)
        __asm__ volatile(".4byte 0xc0001073"); /* the 32-bit unimp (csrrw zero, cycle, zero); "unimp" may be 2 bytes */
#elif defined(CONFIG_ARCH_X86_64)
        __asm__ volatile("ud2");
#endif
        mk_printf("worker: continued after the undefined instruction\n");
    }
    if (starts <= 2) {
        seL4_Word value = *UNMAPPED; /* VM fault: the supervisor restarts this PD */
        MK_CHECK(0, "read %lu from an unmapped address", value);
    }
    *(volatile seL4_Word *)read_only = 1; /* VM fault (permission): the supervisor stops this PD */
    MK_CHECK(0, "wrote to a read-only mapping");
}

void notified(microkit_channel ch)
{
}
