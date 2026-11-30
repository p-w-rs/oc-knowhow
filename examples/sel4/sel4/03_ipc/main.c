/*
 * IPC through an endpoint: a server thread answers calls from the root task.
 *   - Call blocks the caller until the reply; the server learns the badge of the capability the caller used;
 *   - message registers: the first ones travel in CPU registers (4 on AArch64, RISC-V and x86-64), the rest, up to
 *     seL4_MsgMaxLength (120), through the two threads' IPC buffers; the code is the same either way;
 *   - capabilities travel only through a capability with the Grant right, into the slot the receiver named with
 *     seL4_SetCapReceivePath; a capability to the endpoint the message goes through arrives as its badge only
 *     ("unwrapped");
 *   - Send is one-way; NBSend drops the message when no receiver is waiting;
 *   - the reply: on the classic kernel the kernel keeps the caller's reply capability in the server's TCB; on the
 *     MCS kernel the server passes a Reply object to Recv and ReplyRecv.
 * The root task runs at the highest priority (255), the server at 254: the server only runs while the root task is
 * blocked. Only the root task prints; the server answers in its replies.
 */
#include <stdbool.h>
#include <sel4_ex.h>

enum { OP_SUM = 1, OP_TAKE_CAP, OP_STORE, OP_GET };

static seL4_CPtr ep, recv_slot;
#ifdef CONFIG_KERNEL_MCS
static seL4_CPtr reply_obj;
#endif

static void server(ex_thread_t *self)
{
    (void)self;
    seL4_Word badge = 0, stored = 0;
    /* Where a capability that comes with a message is put: (CNode, index, depth). The slot must be empty. */
    seL4_SetCapReceivePath(seL4_CapInitThreadCNode, recv_slot, seL4_WordBits);
#ifdef CONFIG_KERNEL_MCS
    seL4_MessageInfo_t info = seL4_Recv(ep, &badge, reply_obj);
#else
    seL4_MessageInfo_t info = seL4_Recv(ep, &badge);
#endif
    for (;;) {
        seL4_Word length = seL4_MessageInfo_get_length(info);
        seL4_Word out[3] = {0, 0, 0}, out_length = 0;
        bool reply = true;
        switch (seL4_MessageInfo_get_label(info)) {
        case OP_SUM:
            for (seL4_Word i = 0; i < length; i++) {
                out[0] += seL4_GetMR(i);
            }
            out[1] = badge;
            out[2] = length;
            out_length = 3;
            break;
        case OP_TAKE_CAP: {
            seL4_Word caps = seL4_MessageInfo_get_extraCaps(info);
            seL4_Word unwrapped = seL4_MessageInfo_get_capsUnwrapped(info);
            out[0] = caps;
            out[1] = unwrapped;
            out[2] = unwrapped & 1 ? seL4_GetBadge(0) : 0;
            out_length = 3;
            if (caps && !(unwrapped & 1)) {
                /* Use the capability that arrived, then empty the slot for the next one. Syscalls like these may
                 * overwrite the message registers, so the reply's are set after them, below. */
                seL4_Signal(recv_slot);
                seL4_CNode_Delete(seL4_CapInitThreadCNode, recv_slot, seL4_WordBits);
            }
            break;
        }
        case OP_STORE:
            stored = seL4_GetMR(0);
            reply = false; /* sent with Send: there is no caller waiting for a reply */
            break;
        case OP_GET:
            out[0] = stored;
            out_length = 1;
            break;
        }
        for (seL4_Word i = 0; i < out_length; i++) {
            seL4_SetMR(i, out[i]);
        }
        seL4_MessageInfo_t answer = seL4_MessageInfo_new(0, 0, 0, out_length);
        /* ReplyRecv: reply to the caller and wait for the next message, in one system call */
#ifdef CONFIG_KERNEL_MCS
        info = reply ? seL4_ReplyRecv(ep, answer, &badge, reply_obj) : seL4_Recv(ep, &badge, reply_obj);
#else
        info = reply ? seL4_ReplyRecv(ep, answer, &badge) : seL4_Recv(ep, &badge);
#endif
    }
}

/* Call op through cap with n message registers 1..n (and the capability `give`, if not null); the reply's first
 * three message registers into r[], read right after the call: later system calls may overwrite them. */
static seL4_MessageInfo_t call(seL4_CPtr cap, seL4_Word op, seL4_Word n, seL4_CPtr give, seL4_Word r[3])
{
    for (seL4_Word i = 0; i < n; i++) {
        seL4_SetMR(i, i + 1);
    }
    if (give) {
        seL4_SetCap(0, give);
    }
    seL4_MessageInfo_t info = seL4_Call(cap, seL4_MessageInfo_new(op, 0, give ? 1 : 0, n));
    for (int i = 0; i < 3; i++) {
        r[i] = seL4_GetMR(i);
    }
    return info;
}

int main(void)
{
    ex_init("ipc");
    ep = ex_alloc(seL4_EndpointObject, 0);
    recv_slot = ex_slot();
#ifdef CONFIG_KERNEL_MCS
    reply_obj = ex_alloc(seL4_ReplyObject, 0);
    printf("ipc: MCS kernel: the server receives with a Reply object\n");
#else
    printf("ipc: classic kernel: the reply capability lives in the server's TCB\n");
#endif
    static ex_thread_t srv;
    ex_thread_start(&srv, server, 254, seL4_CapNull, 10000, 10000);

    /* Two client capabilities to the same endpoint: all rights and badge 0xA; and Write + GrantReply with badge
     * 0xB (enough to Call: without Grant and without GrantReply a caller could never receive its reply). */
    seL4_CPtr full = ex_mint(ep, seL4_AllRights, 0xA);
    seL4_CPtr no_grant = ex_mint(ep, seL4_CapRights_new(1, 0, 0, 1), 0xB);
    seL4_Word r[3];

    seL4_MessageInfo_t info = call(full, OP_SUM, 4, seL4_CapNull, r);
    EX_CHECK(r[0] == 10 && r[1] == 0xA && r[2] == 4, "sum %lu badge 0x%lx length %lu", (unsigned long)r[0],
             (unsigned long)r[1], (unsigned long)r[2]);
    printf("ipc: Call with 4 words through the capability badged 0xA: sum %lu, the server saw badge 0x%lx; reply "
           "label %lu, length %lu\n", (unsigned long)r[0], (unsigned long)r[1],
           (unsigned long)seL4_MessageInfo_get_label(info), (unsigned long)seL4_MessageInfo_get_length(info));

    call(no_grant, OP_SUM, 30, seL4_CapNull, r);
    EX_CHECK(r[0] == 465 && r[1] == 0xB && r[2] == 30, "sum %lu badge 0x%lx length %lu", (unsigned long)r[0],
             (unsigned long)r[1], (unsigned long)r[2]);
    printf("ipc: Call with 30 words (4 in registers, 26 through the IPC buffers; at most %d) through 0xB: sum %lu\n",
           (int)seL4_MsgMaxLength, (unsigned long)r[0]);

    /* A capability with the message: a notification capability with badge 0x5 */
    seL4_CPtr ntfn = ex_alloc(seL4_NotificationObject, 0);
    seL4_CPtr gift = ex_mint(ntfn, seL4_CanWrite, 0x5);
    seL4_Word signalled = 0;
    call(full, OP_TAKE_CAP, 0, gift, r);
    seL4_Poll(ntfn, &signalled);
    EX_CHECK(r[0] == 1 && r[1] == 0 && signalled == 0x5, "caps %lu unwrapped %lu signalled 0x%lx", (unsigned long)r[0],
             (unsigned long)r[1], (unsigned long)signalled);
    printf("ipc: sent a notification capability through 0xA (Grant): the server received it and signalled it "
           "(badge 0x%lx)\n", (unsigned long)signalled);

    call(no_grant, OP_TAKE_CAP, 0, gift, r);
    seL4_Poll(ntfn, &signalled);
    EX_CHECK(r[0] == 0 && signalled == 0, "caps %lu signalled 0x%lx", (unsigned long)r[0], (unsigned long)signalled);
    printf("ipc: the same through 0xB (no Grant): the message arrived without the capability (extraCaps %lu)\n",
           (unsigned long)r[0]);

    seL4_CPtr own = ex_mint(ep, seL4_AllRights, 0x77);
    call(full, OP_TAKE_CAP, 0, own, r);
    EX_CHECK(r[0] == 1 && r[1] == 1 && r[2] == 0x77, "caps %lu unwrapped %lu badge 0x%lx", (unsigned long)r[0],
             (unsigned long)r[1], (unsigned long)r[2]);
    printf("ipc: sent a capability to the endpoint itself: unwrapped, the server got only its badge 0x%lx\n",
           (unsigned long)r[2]);

    /* One-way messages. The server waits in Recv, so Send delivers 42 at once (the server becomes runnable, but
     * the root task keeps running: higher priority). Nobody is waiting for the NBSend of 99 then: it is dropped. */
    seL4_SetMR(0, 42);
    seL4_Send(full, seL4_MessageInfo_new(OP_STORE, 0, 0, 1));
    seL4_SetMR(0, 99);
    seL4_NBSend(full, seL4_MessageInfo_new(OP_STORE, 0, 0, 1));
    call(full, OP_GET, 0, seL4_CapNull, r);
    EX_CHECK(r[0] == 42, "stored %lu", (unsigned long)r[0]);
    printf("ipc: Send 42, then NBSend 99 while the server was busy: the server stored %lu (the NBSend was dropped)\n",
           (unsigned long)r[0]);

    printf("ipc: OK\n");
    ex_stop();
}
