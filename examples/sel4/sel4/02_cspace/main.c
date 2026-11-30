/*
 * Capabilities and CSpaces: what the CNode operations do and the errors the kernel returns when they cannot.
 *   - Copy, Mint (badge and fewer rights), Move, Mutate (move + new guard), Delete, Revoke (the derivation tree);
 *   - the errors: occupied destination, empty source, badging a badged capability, depth out of range;
 *   - a second CNode addressed by (CNode capability, index, depth), and the guard that lets a CPtr resolve all 64 bits;
 *   - untyped memory: an object that fills a 4 KiB untyped, NotEnoughMemory, Revoke resetting the untyped for reuse,
 *     and device untyped memory that only yields frames.
 * seL4_DebugCapIdentify (debug kernels) shows what a slot holds: the kernel's capability type tag.
 */
#include <sel4_ex.h>

/* Capability type tags as seL4_DebugCapIdentify reports them (the kernel's cap_tag_t, the same on every
 * architecture for these generic objects; frames and page tables have architecture-specific tags). */
enum { TAG_NULL = 0, TAG_UNTYPED = 2, TAG_ENDPOINT = 4, TAG_NOTIFICATION = 6, TAG_CNODE = 10 };

static seL4_Word tag(seL4_CPtr slot)
{
    return seL4_DebugCapIdentify(slot);
}

/* Expect an error from a call (EX_OK expects success); `what` says what was attempted. */
#define EXPECT_ERR(expected, what, call) do { \
        seL4_Error got_ = (call); \
        EX_CHECK(got_ == (expected), "%s: got %s, expected %s", what, ex_err_name(got_), ex_err_name(expected)); \
        printf("cspace:   %-46s -> %s\n", what, ex_err_name(got_)); \
    } while (0)

int main(void)
{
    ex_init("cspace");
    seL4_CPtr root = seL4_CapInitThreadCNode;
    printf("cspace: the root CNode has 2^%lu slots; a CPtr is a slot number looked up at depth %d\n",
           (unsigned long)ex_bi->initThreadCNodeSizeBits, (int)seL4_WordBits);

    /* ---- Copy, Mint, Move, Delete, and the errors */
    seL4_CPtr ep = ex_alloc(seL4_EndpointObject, 0);
    seL4_CPtr copy = ex_slot(), minted = ex_slot(), moved = ex_slot(), empty = ex_slot();
    EX_OK(seL4_CNode_Copy(root, copy, seL4_WordBits, root, ep, seL4_WordBits, seL4_AllRights));
    EX_OK(seL4_CNode_Mint(root, minted, seL4_WordBits, root, ep, seL4_WordBits, seL4_AllRights, 0x10));
    EX_CHECK(tag(copy) == TAG_ENDPOINT && tag(minted) == TAG_ENDPOINT, "copies are not endpoint capabilities");
    printf("cspace: endpoint in slot %lu; Copy -> slot %lu, Mint with badge 0x10 -> slot %lu\n",
           (unsigned long)ep, (unsigned long)copy, (unsigned long)minted);
    EXPECT_ERR(seL4_DeleteFirst, "Copy into an occupied slot",
               seL4_CNode_Copy(root, copy, seL4_WordBits, root, ep, seL4_WordBits, seL4_AllRights));
    EXPECT_ERR(seL4_FailedLookup, "Copy from an empty slot",
               seL4_CNode_Copy(root, moved, seL4_WordBits, root, empty, seL4_WordBits, seL4_AllRights));
    /* A badge is set once: minting a badged capability with another badge would change it. */
    EXPECT_ERR(seL4_IllegalOperation, "Mint a badged capability with a new badge",
               seL4_CNode_Mint(root, moved, seL4_WordBits, root, minted, seL4_WordBits, seL4_AllRights, 0x20));
    EXPECT_ERR(seL4_RangeError, "Copy with destination depth 0",
               seL4_CNode_Copy(root, moved, 0, root, ep, seL4_WordBits, seL4_AllRights));
    EX_OK(seL4_CNode_Move(root, moved, seL4_WordBits, root, copy, seL4_WordBits));
    EX_CHECK(tag(copy) == TAG_NULL && tag(moved) == TAG_ENDPOINT, "Move left the source occupied");
    EX_OK(seL4_CNode_Delete(root, moved, seL4_WordBits));
    EX_CHECK(tag(moved) == TAG_NULL, "Delete left the slot occupied");
    printf("cspace: Move emptied the source, Delete emptied the slot\n");

    /* ---- Rights: a notification capability without Write cannot signal. The kernel refuses the Send; seL4_Signal
     * cannot report it (a Send has no reply), so the notification simply stays empty. */
    seL4_CPtr ntfn = ex_alloc(seL4_NotificationObject, 0);
    seL4_CPtr read_only = ex_mint(ntfn, seL4_CanRead, 0);
    seL4_CPtr writer = ex_mint(ntfn, seL4_CanWrite, 0x1);
    seL4_Word badge = 0;
    seL4_Signal(read_only);
    seL4_Poll(ntfn, &badge);
    EX_CHECK(badge == 0, "a read-only capability signalled (badge 0x%lx)", (unsigned long)badge);
    seL4_Signal(writer);
    seL4_Poll(ntfn, &badge);
    EX_CHECK(badge == 0x1, "the write capability did not signal (badge 0x%lx)", (unsigned long)badge);
    printf("cspace: Signal through a read-only copy: nothing (badge 0); through a write copy: badge 0x%lx\n",
           (unsigned long)badge);

    /* ---- Revoke deletes everything derived from a capability (copies and mints), wherever they are */
    seL4_CPtr child = ex_alloc(seL4_CapTableObject, 4); /* a CNode with 2^4 slots */
    EX_CHECK(tag(child) == TAG_CNODE, "CapTableObject did not give a CNode capability");
    seL4_CPtr d1 = ex_mint(ep, seL4_AllRights, 0x1), d2 = ex_mint(ep, seL4_CanWrite, 0x2);
    /* Into the child CNode: (CNode capability, index, depth) with depth = the 4 bits its radix resolves */
    EX_OK(seL4_CNode_Copy(child, 3, 4, root, ep, seL4_WordBits, seL4_AllRights));
    /* Depth 64 from a CNode that resolves 4 bits leaves 60 bits unresolved: a failed lookup */
    EXPECT_ERR(seL4_FailedLookup, "Copy at depth 64 into a 4-bit CNode",
               seL4_CNode_Copy(child, 4, seL4_WordBits, root, ep, seL4_WordBits, seL4_AllRights));
    /* Mutate (a Move that also sets the capability data): a guard of 60 zero bits makes the CNode resolve all 64
     * bits, so plain slot numbers at depth seL4_WordBits work, as for the root CNode (radix 12, guard 52). */
    seL4_CPtr guarded = ex_slot();
    EX_OK(seL4_CNode_Mutate(root, guarded, seL4_WordBits, root, child, seL4_WordBits,
                            seL4_CNode_CapData_new(0, seL4_WordBits - 4).words[0]));
    EX_OK(seL4_CNode_Copy(guarded, 4, seL4_WordBits, root, ep, seL4_WordBits, seL4_AllRights));
    printf("cspace: copied into slots 3 (depth 4) and 4 (depth %d, after Mutate set a 60-bit guard) of a 16-slot "
           "CNode\n", (int)seL4_WordBits);
    EX_OK(seL4_CNode_Revoke(root, ep, seL4_WordBits));
    EX_CHECK(tag(ep) == TAG_ENDPOINT, "Revoke deleted the capability itself");
    EX_CHECK(tag(minted) == TAG_NULL && tag(d1) == TAG_NULL && tag(d2) == TAG_NULL, "Revoke left a minted copy");
    /* An empty slot of the child CNode: Copy out of it fails like any lookup of an empty slot */
    EXPECT_ERR(seL4_FailedLookup, "Copy from a revoked slot of the child CNode",
               seL4_CNode_Copy(root, ex_slot(), seL4_WordBits, guarded, 4, seL4_WordBits, seL4_AllRights));
    printf("cspace: Revoke on the endpoint deleted its 3 badged copies in the root CNode and 2 copies in the child "
           "CNode\n");

    /* ---- Untyped memory: retype until it is full, revoke, reuse */
    seL4_CPtr small = ex_alloc(seL4_UntypedObject, 12); /* a 4 KiB untyped carved from the large one */
    seL4_CPtr cnode_slot = ex_slot(), ep_slot = ex_slot();
    /* A CNode of 2^7 slots of 2^seL4_SlotBits (32) bytes fills the 4 KiB exactly */
    EX_OK(seL4_Untyped_Retype(small, seL4_CapTableObject, 12 - seL4_SlotBits, root, 0, 0, cnode_slot, 1));
    EXPECT_ERR(seL4_NotEnoughMemory, "Retype an endpoint from a full untyped",
               seL4_Untyped_Retype(small, seL4_EndpointObject, 0, root, 0, 0, ep_slot, 1));
    EX_OK(seL4_CNode_Revoke(root, small, seL4_WordBits)); /* deletes the CNode, the untyped is empty again */
    EX_CHECK(tag(cnode_slot) == TAG_NULL, "Revoke on the untyped left the CNode");
    EX_OK(seL4_Untyped_Retype(small, seL4_EndpointObject, 0, root, 0, 0, ep_slot, 1));
    printf("cspace: a 4 KiB untyped: one 128-slot CNode fills it, an endpoint then needs memory it lacks; after "
           "Revoke the endpoint fits\n");

    /* Device untyped (memory-mapped I/O) yields frames and smaller untypeds, never kernel objects */
    seL4_CPtr device = seL4_CapNull;
    for (seL4_CPtr cap = ex_bi->untyped.start; cap < ex_bi->untyped.end && !device; cap++) {
        seL4_UntypedDesc *u = &ex_bi->untypedList[cap - ex_bi->untyped.start];
        if (u->isDevice && u->sizeBits >= seL4_PageBits) {
            device = cap;
        }
    }
    EX_CHECK(device != seL4_CapNull, "no device untyped");
    EXPECT_ERR(seL4_InvalidArgument, "Retype an endpoint from device untyped",
               seL4_Untyped_Retype(device, seL4_EndpointObject, 0, root, 0, 0, ex_slot(), 1));
    EX_OK(seL4_Untyped_Retype(device, EX_FRAME_OBJECT, 0, root, 0, 0, ex_slot(), 1));
    printf("cspace: device untyped at 0x%lx: an endpoint is refused, a 4 KiB frame is fine\n",
           (unsigned long)ex_bi->untypedList[device - ex_bi->untyped.start].paddr);

    printf("cspace: OK\n");
    ex_stop();
}
