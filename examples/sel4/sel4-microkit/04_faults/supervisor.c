/*
 * The supervisor handles its child's faults in fault(): the fault message (label = fault type, message registers =
 * details) arrives on the supervisor's endpoint like a call from the child, which stays blocked until it is answered.
 *   - return true: libmicrokit replies with *reply_msginfo. For a user exception a reply with label 0 resumes the
 *     child, and its message registers overwrite the child's registers in the order of the fault message
 *     (FaultIP first); a VM fault's reply restarts the faulting instruction, so the cause must be fixed first.
 *   - return false: no reply. microkit_pd_restart (TCB_WriteRegisters with resume) and microkit_pd_stop
 *     (TCB_Suspend) both cancel the pending reply, so there is nothing left to answer.
 */
#include <microkit.h>
#include <mk_ex.h>

#define WORKER 1                 /* the child's id in faults.system */
#define WORKER_ENTRY 0x200000    /* microkit.ld links every PD at 0x200000 with _start first */
#define WORKER_UNMAPPED 0x10000000
#define WORKER_READ_ONLY 0x4000000

#if defined(CONFIG_ARCH_X86_64)
#define UNDEFINED_LENGTH 2       /* ud2 */
#else
#define UNDEFINED_LENGTH 4       /* udf #0; the 32-bit RISC-V unimp */
#endif

static int restarts;

void init(void)
{
    mk_printf("supervisor: init\n");
}

void notified(microkit_channel ch)
{
}

seL4_Bool fault(microkit_child child, microkit_msginfo msginfo, microkit_msginfo *reply_msginfo)
{
    MK_CHECK(child == WORKER, "fault from child %u", child);
    seL4_Word label = microkit_msginfo_get_label(msginfo);
    if (label == seL4_Fault_UserException) {
        seL4_Word ip = microkit_mr_get(seL4_UserException_FaultIP);
        mk_printf("supervisor: UserException from the worker: number 0x%lx at ip 0x%lx; replying with ip + %d, so "
                  "it continues after the instruction\n", microkit_mr_get(seL4_UserException_Number), ip,
                  UNDEFINED_LENGTH);
        microkit_mr_set(0, ip + UNDEFINED_LENGTH);
        *reply_msginfo = microkit_msginfo_new(0, 1);
        return seL4_True;
    }
    MK_CHECK(label == seL4_Fault_VMFault, "unexpected fault label %lu", label);
    seL4_Word addr = microkit_mr_get(seL4_VMFault_Addr), ip = microkit_mr_get(seL4_VMFault_IP);
    seL4_Word fsr = microkit_mr_get(seL4_VMFault_FSR);
    if (addr == WORKER_UNMAPPED && restarts < 2) {
        restarts++;
        mk_printf("supervisor: VMFault: the worker read unmapped address 0x%lx at ip 0x%lx (fsr 0x%lx): restart %d "
                  "at its entry point\n", addr, ip, fsr, restarts);
        microkit_pd_restart(child, WORKER_ENTRY);
        return seL4_False;
    }
    MK_CHECK(addr == WORKER_READ_ONLY && restarts == 2, "VM fault at 0x%lx after %d restarts", addr, restarts);
    mk_printf("supervisor: VMFault: the worker wrote to its read-only page at 0x%lx (fsr 0x%lx): stopping it\n", addr,
              fsr);
    microkit_pd_stop(child);
    mk_printf("faults: OK\n");
    return seL4_False;
}
