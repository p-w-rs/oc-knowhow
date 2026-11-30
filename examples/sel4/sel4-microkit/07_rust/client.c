/*
 * A C protection domain calling a Rust one: to the kernel and the Microkit tool both are just ELF files with the same
 * symbols and the same event loop, so the language of a PD does not show anywhere in the system description.
 */
#include <microkit.h>
#include <mk_ex.h>

#define LABEL_ADD 1
#define LABEL_REVERSE 2

char *shared;
seL4_Word server_channel;

void init(void)
{
    microkit_mr_set(0, 40);
    microkit_mr_set(1, 2);
    microkit_ppcall(server_channel, microkit_msginfo_new(LABEL_ADD, 2));
    seL4_Word sum = microkit_mr_get(0);
    MK_CHECK(sum == 42, "40 + 2 = %lu", sum);

    const char text[] = "from C to Rust and back";
    seL4_Word length = sizeof text - 1;
    for (seL4_Word i = 0; i < length; i++) {
        shared[i] = text[i];
    }
    microkit_mr_set(0, length);
    microkit_ppcall(server_channel, microkit_msginfo_new(LABEL_REVERSE, 1));
    MK_CHECK(microkit_mr_get(0) == length, "reversed %lu bytes", microkit_mr_get(0));
    for (seL4_Word i = 0; i < length; i++) {
        MK_CHECK(shared[i] == text[length - 1 - i], "byte %lu is '%c'", i, shared[i]);
    }
    shared[length] = 0;
    mk_printf("client (C): the Rust server added 40 + 2 = %lu and reversed the shared text: \"%s\"\n", sum, shared);
    microkit_notify(server_channel);
}

void notified(microkit_channel ch)
{
    MK_CHECK(ch == server_channel, "notification on channel %u", ch);
    mk_printf("client (C): notified back by the Rust server\n");
    mk_printf("rust: OK\n");
}
