/*
 * The protection domain every case refers to (pd.elf). Its two variables are setvar targets: buf_vaddr has the size
 * of a word, as setvar requires; small_var does not.
 */
#include <microkit.h>

seL4_Word buf_vaddr;
volatile seL4_Uint32 small_var;

void init(void)
{
    small_var = 1;
}

void notified(microkit_channel ch)
{
}
