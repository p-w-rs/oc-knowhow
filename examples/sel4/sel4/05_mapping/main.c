/*
 * Virtual memory: mapping frames into the root task's VSpace.
 *   - the kernel walks the paging structures from the VSpace root; where one is missing, Page_Map fails with
 *     seL4_FailedLookup and seL4_MappingFailedLookupLevel() says how many address bits the missing structure would
 *     translate. The caller retypes one from untyped memory, maps it and tries again. AArch64 (since seL4 13.0.0)
 *     and RISC-V have one page-table object for every level; x86-64 has PDPT, page directory and page table
 *     (common/sel4_ex.h, ex_map_missing_level);
 *   - frames retyped from RAM are zero-filled; a frame capability can be mapped once; a copy of the capability maps
 *     the same frame again, with its own rights; addresses must be aligned to the page size;
 *   - a 2 MiB page fills an entry of the level that translates 21 bits, with no page table below it;
 *   - Unmap removes a mapping; the frame and its contents stay.
 * 0x40000000 starts a 1 GiB region that holds no mapping yet on any of the three architectures (the root task's
 * image, IPC buffer and boot info sit in the first megabytes).
 */
#include <sel4_ex.h>

#define BASE ((seL4_Word)0x40000000)

#if defined(CONFIG_ARCH_AARCH64)
#define LARGE_PAGE_OBJECT seL4_ARM_LargePageObject
#define page_unmap seL4_ARM_Page_Unmap
#define page_get_address seL4_ARM_Page_GetAddress
#elif defined(CONFIG_ARCH_RISCV)
#define LARGE_PAGE_OBJECT seL4_RISCV_Mega_Page
#define page_unmap seL4_RISCV_Page_Unmap
#define page_get_address seL4_RISCV_Page_GetAddress
#elif defined(CONFIG_ARCH_X86_64)
#define LARGE_PAGE_OBJECT seL4_X86_LargePageObject
#define page_unmap seL4_X86_Page_Unmap
#define page_get_address seL4_X86_Page_GetAddress
#endif

static volatile seL4_Word *at(seL4_Word vaddr)
{
    return (volatile seL4_Word *)vaddr;
}

static seL4_Word paddr_of(seL4_CPtr frame)
{
    __auto_type r = page_get_address(frame);
    EX_CHECK(r.error == seL4_NoError, "Page_GetAddress: %s", ex_err_name(r.error));
    return r.paddr;
}

int main(void)
{
    ex_init("mapping");

    /* ---- Map, adding the missing paging structures */
    seL4_CPtr frame = ex_alloc(EX_FRAME_OBJECT, 0);
    seL4_Word levels[4];
    int missing = 0;
    seL4_Error err;
    while ((err = ex_page_map(frame, BASE, seL4_ReadWrite)) == seL4_FailedLookup) {
        EX_CHECK(missing < 4, "still failing after adding %d paging structures", missing);
        levels[missing++] = seL4_MappingFailedLookupLevel();
        EX_OK(ex_map_missing_level(BASE));
    }
    EX_OK(err);
    EX_CHECK(missing == 2 && levels[0] == 30 && levels[1] == 21, "%d missing levels (%lu, %lu)", missing,
             (unsigned long)levels[0], (unsigned long)levels[1]);
    printf("mapping: Page_Map at 0x%lx failed twice: no structure for the next %lu bits, then for %lu bits; mapped "
           "after adding both\n", (unsigned long)BASE, (unsigned long)levels[0], (unsigned long)levels[1]);

    seL4_Word first = *at(BASE);
    *at(BASE) = 0xC0FFEE;
    seL4_Word paddr = paddr_of(frame);
    EX_CHECK(first == 0, "a new frame read 0x%lx", (unsigned long)first);
    printf("mapping: the new frame read 0 (frames retyped from RAM are zeroed); wrote 0xc0ffee; physical address "
           "0x%lx\n", (unsigned long)paddr);

    /* ---- One capability, one mapping; a copy of the capability, another mapping */
    err = ex_page_map(frame, BASE + 0x1000, seL4_ReadWrite);
    EX_CHECK(err == seL4_InvalidArgument, "mapping one capability twice gave %s", ex_err_name(err));
    seL4_CPtr alias = ex_slot();
    EX_OK(seL4_CNode_Copy(seL4_CapInitThreadCNode, alias, seL4_WordBits, seL4_CapInitThreadCNode, frame,
                          seL4_WordBits, seL4_AllRights));
    EX_OK(ex_page_map(alias, BASE + 0x1000, seL4_CanRead));
    seL4_Word through_alias = *at(BASE + 0x1000);
    EX_CHECK(through_alias == 0xC0FFEE && paddr_of(alias) == paddr, "the copy reads 0x%lx",
             (unsigned long)through_alias);
    printf("mapping: the same capability at a 2nd address: %s; a copy of it maps the frame read-only at 0x%lx and "
           "reads 0x%lx\n", ex_err_name(err), (unsigned long)(BASE + 0x1000), (unsigned long)through_alias);

    seL4_CPtr other = ex_alloc(EX_FRAME_OBJECT, 0);
    err = ex_page_map(other, BASE + 0x2001, seL4_ReadWrite);
    EX_CHECK(err == seL4_AlignmentError, "an unaligned address gave %s", ex_err_name(err));
    printf("mapping: a 4 KiB frame at 0x%lx: %s\n", (unsigned long)(BASE + 0x2001), ex_err_name(err));

    /* ---- A 2 MiB page in the next entry of the level that translates 21 bits */
    seL4_CPtr large = ex_alloc(LARGE_PAGE_OBJECT, 0);
    seL4_Word large_at = BASE + ((seL4_Word)1 << seL4_LargePageBits);
    EX_OK(ex_page_map(large, large_at, seL4_ReadWrite));
    seL4_Word last = large_at + ((seL4_Word)1 << seL4_LargePageBits) - sizeof(seL4_Word);
    *at(last) = 42;
    EX_CHECK(*at(last) == 42, "the 2 MiB page did not keep a value");
    printf("mapping: a 2 MiB page at 0x%lx mapped at once (no page table below it); its last word holds %lu\n",
           (unsigned long)large_at, (unsigned long)*at(last));

    /* ---- Unmap: the mapping goes, the frame stays */
    EX_OK(page_unmap(frame));
    EX_OK(ex_page_map(frame, BASE + 0x3000, seL4_ReadWrite));
    seL4_Word kept = *at(BASE + 0x3000);
    EX_CHECK(kept == 0xC0FFEE && *at(BASE + 0x1000) == 0xC0FFEE, "after Unmap and Map: 0x%lx", (unsigned long)kept);
    printf("mapping: unmapped the frame, mapped it again at 0x%lx: it still holds 0x%lx, and the read-only copy at "
           "0x%lx still sees it\n", (unsigned long)(BASE + 0x3000), (unsigned long)kept, (unsigned long)(BASE + 0x1000));

    printf("mapping: OK\n");
    ex_stop();
}
