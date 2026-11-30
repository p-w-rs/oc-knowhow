/*
 * Faults: when a thread does something the kernel cannot complete, the kernel stops it and sends a fault message to its
 * fault endpoint, as if the thread had called it. The handler reads the message, may repair the cause, and replies to
 * let the thread continue — or never replies, and the thread stays blocked.
 *   - VM fault: a load from an address with nothing mapped. The handler maps a frame there; the reply restarts the
 *     load, which now succeeds.
 *   - User exception: an undefined instruction. The reply sets the instruction pointer past it (message register 0,
 *     label 0): the thread continues after it.
 *   - Invoking an empty slot is not a fault: the call returns seL4_InvalidCapability as the label of its "reply".
 *   - Cap fault in the receive phase: Wait on an empty slot. The handler puts a notification capability into that slot,
 *     signals it and replies; the Wait runs again and returns the signal.
 *   - Cap fault in the send phase: a call through a CPtr that does not resolve. Nothing to repair: no reply.
 * The fault endpoint: on the classic kernel a CPtr in the thread's CSpace, looked up when the fault happens; on the MCS
 * kernel a capability copied into the TCB (TCB_SetSchedParams, TCB_SetSpace) when the thread is configured. Either way
 * it must allow Send and Grant or GrantReply, and its badge tells the handler which thread faulted.
 */
#include <sel4_ex.h>

#define FAULT_ADDR ((seL4_Word)0x50000000)                 /* nothing is mapped there */
#define BAD_CPTR ((seL4_CPtr)1 << (seL4_WordBits - 1))       /* fails the root CNode's guard (52 zero bits) */
#define THREAD_BADGE 0xF

static seL4_CPtr empty_call_slot, empty_wait_slot;
static volatile seL4_Word vm_value, after_exception, call_label, wait_badge;

static void undefined_instruction(void)
{
#if defined(CONFIG_ARCH_AARCH64)
    __asm__ volatile("udf #0");     /* 4 bytes */
#elif defined(CONFIG_ARCH_RISCV)
    __asm__ volatile("unimp");      /* 2 bytes (c.unimp) when the C extension is on, else 4 */
#elif defined(CONFIG_ARCH_X86_64)
    __asm__ volatile("ud2");        /* 2 bytes */
#endif
}

/* Length of the instruction at ip, to step over it */
static seL4_Word instruction_length(seL4_Word ip)
{
#if defined(CONFIG_ARCH_AARCH64)
    (void)ip;
    return 4;
#elif defined(CONFIG_ARCH_RISCV)
    return (*(volatile seL4_Uint16 *)ip & 3) == 3 ? 4 : 2; /* the low two bits are 11 only for 32-bit instructions */
#elif defined(CONFIG_ARCH_X86_64)
    (void)ip;
    return 2;                                               /* ud2 */
#endif
}

static void faulter(ex_thread_t *self)
{
    vm_value = *(volatile seL4_Word *)FAULT_ADDR;
    undefined_instruction();
    after_exception = 1;
    seL4_MessageInfo_t info = seL4_Call(empty_call_slot, seL4_MessageInfo_new(0, 0, 0, 0));
    call_label = seL4_MessageInfo_get_label(info);
    seL4_Word badge = 0;
    seL4_Wait(empty_wait_slot, &badge);
    wait_badge = badge;
    seL4_Call(BAD_CPTR, seL4_MessageInfo_new(0, 0, 0, 0));
    ex_thread_exit(self); /* not reached: the last fault is never answered */
}

static const char *lookup_failure(seL4_Word type)
{
    static const char *const names[] = { "seL4_NoFailure", "seL4_InvalidRoot", "seL4_MissingCapability",
                                         "seL4_DepthMismatch", "seL4_GuardMismatch" };
    return type < 5 ? names[type] : "?";
}

int main(void)
{
    ex_init("faults");
    seL4_CPtr root = seL4_CapInitThreadCNode;
    seL4_CPtr ep = ex_alloc(seL4_EndpointObject, 0);
    seL4_CPtr fault_ep = ex_mint(ep, seL4_AllRights, THREAD_BADGE);
#ifdef CONFIG_KERNEL_MCS
    seL4_CPtr reply_obj = ex_alloc(seL4_ReplyObject, 0);
#endif
    seL4_CPtr ntfn = ex_alloc(seL4_NotificationObject, 0);
    empty_call_slot = ex_slot();
    empty_wait_slot = ex_slot();
    static ex_thread_t thread;
    ex_thread_start(&thread, faulter, 200, fault_ep, 10000, 10000);

    for (;;) {
        seL4_Word badge = 0;
#ifdef CONFIG_KERNEL_MCS
        seL4_MessageInfo_t info = seL4_Recv(ep, &badge, reply_obj);
#else
        seL4_MessageInfo_t info = seL4_Recv(ep, &badge);
#endif
        /* Copy the fault's message registers before any other system call: the next one may overwrite them. */
        seL4_Word mr[8];
        for (int i = 0; i < 8; i++) {
            mr[i] = seL4_GetMR(i);
        }
        seL4_Word label = seL4_MessageInfo_get_label(info);
        EX_CHECK(badge == THREAD_BADGE, "fault message with badge 0x%lx", (unsigned long)badge);
        seL4_MessageInfo_t answer = seL4_MessageInfo_new(0, 0, 0, 0);

        if (label == seL4_Fault_VMFault) {
            seL4_Word addr = mr[seL4_VMFault_Addr], ip = mr[seL4_VMFault_IP];
            EX_CHECK(addr == FAULT_ADDR, "VM fault at 0x%lx", (unsigned long)addr);
            /* The thread shares the root task's VSpace: mapping the frame here maps it for both. */
            ex_map(ex_alloc(EX_FRAME_OBJECT, 0), addr & ~(seL4_Word)((1 << seL4_PageBits) - 1), seL4_ReadWrite);
            *(volatile seL4_Word *)FAULT_ADDR = 0x1234;
            printf("faults: VMFault: %s at 0x%lx from ip 0x%lx (FSR 0x%lx): mapped a frame there holding 0x1234 and "
                   "replied, so the load runs again\n", mr[seL4_VMFault_PrefetchFault] ? "instruction fetch" : "data access",
                   (unsigned long)addr, (unsigned long)ip, (unsigned long)mr[seL4_VMFault_FSR]);
        } else if (label == seL4_Fault_UserException) {
            seL4_Word ip = mr[seL4_UserException_FaultIP], length = instruction_length(ip);
            seL4_SetMR(0, ip + length);  /* the reply's message registers overwrite the thread's FaultIP (and SP, …) */
            answer = seL4_MessageInfo_new(0, 0, 0, 1); /* label 0: resume; any other label leaves it stopped */
            printf("faults: UserException: number 0x%lx, code 0x%lx at ip 0x%lx: replied with ip + %lu, so it continues "
                   "after the instruction\n", (unsigned long)mr[seL4_UserException_Number],
                   (unsigned long)mr[seL4_UserException_Code], (unsigned long)ip, (unsigned long)length);
        } else if (label == seL4_Fault_CapFault && mr[seL4_CapFault_InRecvPhase]) {
            seL4_Word addr = mr[seL4_CapFault_Addr];
            EX_CHECK(addr == empty_wait_slot, "receive-phase cap fault on CPtr 0x%lx", (unsigned long)addr);
            EX_OK(seL4_CNode_Mint(root, addr, seL4_WordBits, root, ntfn, seL4_WordBits, seL4_AllRights, 0x99));
            seL4_Signal(addr);
            printf("faults: CapFault in the receive phase on slot %lu (%s): put a notification there, signalled it "
                   "and replied, so the Wait runs again\n", (unsigned long)addr,
                   lookup_failure(mr[seL4_CapFault_LookupFailureType]));
        } else if (label == seL4_Fault_CapFault) {
            seL4_Word addr = mr[seL4_CapFault_Addr];
            EX_CHECK(addr == BAD_CPTR, "send-phase cap fault on CPtr 0x%lx", (unsigned long)addr);
            printf("faults: CapFault in the send phase on CPtr 0x%lx (%s, %lu bits left to resolve): not answered, "
                   "the thread stays blocked\n", (unsigned long)addr,
                   lookup_failure(mr[seL4_CapFault_LookupFailureType]), (unsigned long)mr[seL4_CapFault_BitsLeft]);
            break;
        } else {
            EX_CHECK(0, "unexpected fault label %lu", (unsigned long)label);
        }
#ifdef CONFIG_KERNEL_MCS
        seL4_Send(reply_obj, answer);
#else
        seL4_Reply(answer);
#endif
    }

    EX_CHECK(vm_value == 0x1234, "the load read 0x%lx", (unsigned long)vm_value);
    EX_CHECK(after_exception == 1, "the thread did not continue after the undefined instruction");
    EX_CHECK(call_label == seL4_InvalidCapability, "Call on an empty slot returned label %lu", (unsigned long)call_label);
    EX_CHECK(wait_badge == 0x99, "the Wait returned 0x%lx", (unsigned long)wait_badge);
    printf("faults: the thread read 0x%lx after its VM fault, ran past the undefined instruction, got %s from a Call on "
           "an empty slot (no fault) and badge 0x%lx from the repaired Wait\n", (unsigned long)vm_value,
           ex_err_name((seL4_Error)call_label), (unsigned long)wait_badge);
    printf("faults: OK\n");
    ex_stop();
}
