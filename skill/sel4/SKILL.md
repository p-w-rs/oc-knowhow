---
name: sel4
description: seL4 17.0.0 at expert level — the ecosystem map and the kernel API with its design rationale — capabilities and CSpace addressing (guards, depth, CPtr resolution), Untyped_Retype (alignment, watermark, device untyped), rights, badges, Mint/Copy/Move/Mutate/Revoke, endpoints and Call/ReplyRecv/NBSendRecv, message registers and the IPC buffer, capability transfer, notifications, TCBs and starting threads, faults and fault handlers, MCS scheduling contexts (budgets, refills, passive servers, timeout faults), domains, interrupts, VSpaces per architecture, boot info, debug syscalls, kernel configuration and verified configs, 13→17 API changes, QEMU pitfalls. Load before writing, debugging or explaining code that uses libsel4; sel4-userland for builds, sel4test, CAmkES and capDL; sel4-microkit; sel4-sddf for drivers and LionsOS; sel4-verification for proofs.
---

# seL4: capabilities, IPC, faults and CPU time at the kernel API

Pinned: seL4 **17.0.0** (30 Oct 2026, kernel commit `62e345c`, libsel4 included), seL4_tools `6493e0c`, sel4runtime
`86489cf`, QEMU **11.1.3**. "(verified)" = reproduced at these pins by this skill's examples or a recorded probe,
booted in QEMU (`virt` boards for aarch64 and riscv64, pc99 for x86_64; classic and MCS kernels) on an Apple silicon
Mac (macOS); "three hosts" = also on an x86-64 PC (Linux) and a Jetson AGX Orin (Linux aarch64). Everything else is
from the source at the pin: `path:lines` = kernel repository, `seL4_tools:` and `QEMU:` prefixes for those trees,
`manual §n` = the 17.0.0 manual; where manual and code disagree, the code wins. Library ids: `sel4-source` (kernel,
libsel4, `configs/`, CHANGES.md), `sel4-manual-17-0-0` (API reference), `sel4-docs-source` (docs.sel4.systems),
`sel4-sel4test-source` (working uses of almost every invocation), `sel4-whitepaper-heiser` (what seL4 is and is
not), `sel4-tocs16-heiser` (why it looks this way; supersedes `sel4-sosp13-elphinstone`), `sel4-eurosys18-lyons`
(MCS design), `sel4-cacm20-heiser` (history), `sel4-ieee-reliability26-heiser` (2026 overview). Related:
**sel4-userland** (CMake builds, sel4runtime, seL4_libs, sel4test, capDL, CAmkES, Rust root tasks),
**sel4-microkit**, **sel4-sddf** (drivers, LionsOS, libvmm), **sel4-verification** (what is proved, and when).

## The seL4 world (Nov 2026)

| Component | Version | Role | Skill |
|---|---|---|---|
| seL4 kernel, libsel4, manual | 17.0.0 (2026-10-30) | the microkernel and its C API | **sel4** |
| seL4_tools, sel4runtime, musllibc | pinned commits | CMake helpers, ELF loader, C runtime | sel4-userland |
| seL4_libs, util_libs, sel4test, sel4bench | pinned commits | libraries, tests, benchmarks | sel4-userland |
| capDL, CAmkES | 0.6.1, 3.13.1 | static system specs, component framework | sel4-userland |
| rust-sel4 | v6.0.0 (2026-10-30) | Rust bindings, root-task runtime, capDL initializer | sel4-userland |
| Microkit | 2.4.0 (2026-10-30) | static systems of protection domains (MCS kernel) | sel4-microkit |
| sDDF, LionsOS, libvmm | 0.7.0, 0.4.0, 0.2.0 (Aug 2026) | drivers, a static OS, virtual machines | sel4-sddf |
| l4v | seL4-17.0.0 | Isabelle/HOL proofs, binary verification | sel4-verification |

## Ground truth first

- Every invocation and its parameter order: `libsel4/include/interfaces/object-api.xml` (+ `object-api-arch.xml`,
  `object-api-sel4-arch.xml`); syscall numbers: `libsel4/include/api/syscall.xml`. Read them or the generated
  headers, not memory: most seL4 material online predates 13.0 (see "Old code → 17.0.0").
- **Names, never numbers**: object-type numbers shift by 2 on MCS (`libsel4/include/sel4/objecttype.h:8-19`),
  `seL4_Fault_VMFault` is 5 classic and 6 MCS (`libsel4/arch_include/arm/sel4/arch/shared_types.bf:9-38`), syscall
  numbers differ (below). Compile against the libsel4 generated for the exact configuration; other languages read
  the build's `gen_config.json` and `invocations_all.json`.
- `KernelVerificationBuild` defaults **ON** and then forbids `KernelDebugBuild` and `KernelPrinting`
  (`config.cmake:216-248`): no `seL4_DebugPutChar`, no kernel messages, no `userError` text saying why an
  invocation failed. Debug kernels come from `ApplyCommonReleaseVerificationSettings(FALSE FALSE)` (sel4-userland).

## Why the kernel looks like this

seL4 keeps only what cannot be done safely at user level — address spaces, threads, IPC, capability-based access
control and (MCS) CPU-time budgets; drivers, allocators, pagers and naming are user-level servers
(`sel4-tocs16-heiser`, `sel4-whitepaper-heiser`). This shapes the whole API:
- **All authority is a capability** in a CNode slot, and every system call names one by CPtr: a thread can touch
  exactly what its CSpace holds; delegation = Copy/Mint, withdrawal = Revoke.
- **No kernel heap**: kernel objects are carved from untyped memory that user level owns, so each subsystem pays for
  its own kernel memory and cannot exhaust anybody else's; the kernel keeps one free index per untyped plus the
  derivation tree, cheap and provable (hence Retype's watermark rules).
- **One synchronous IPC primitive plus notifications**, no buffering in the kernel; faults and timeouts arrive as
  IPC, so paging, restart and emulation policy live in user-level handlers.
- **MCS makes CPU time a capability**: a scheduling context bounds how long a thread runs, independently of its
  priority, and passive servers run on their callers' time (`sel4-eurosys18-lyons`).

## What changed 13.0 → 17.0 (`CHANGES.md` line numbers)

- **13.0.0** (2024-07-01, :639): AArch64 PageDirectory/PageUpperDirectory removed, `seL4_ARM_PageTable` maps at
  whatever level the walk stops (:749-758); fixed root CNode slots, absent caps null (:837-839);
  `seL4_MinSchedContextBits` = 7 holds only the 2 minimum refills, `seL4_TimeoutMsg` → `seL4_Timeout_Msg`
  (:811-829, :870-873); `seL4_BootInfoFrameSize/Bits`; SMC capability; printing without debug build (:846).
- **14.0.0** (2025-11-25, :506): `seL4_TCB_SetFlags` + `seL4_TCBFlag_fpuDisabled` replace lazy FPU switching
  (:536-538, :632-635); Arm `SGISignal` caps via `seL4_IRQControl_IssueSGISignal` (:571-578); `invocations_all.json`.
- **15.0.0** (2026-03-31, :460): run-time domain schedules (`seL4_DomainSet_ScheduleConfigure`, `ScheduleSetStart`,
  RFC-20), MCS durations in timer ticks (:464-465, :500-502); `LibSel4UseThreadLocals`.
- **16.0.0** (2026-07-22, :347): MCS on RISC-V 64 proved functionally correct (:351-352); `seL4_UserVSpaceTop`
  (inclusive) replaces `seL4_UserTop` (:395-399); Read/WriteRegisters honour `count`.
- **17.0.0** (2026-10-30, :35), security: any x86 thread could triple-fault the system via `NT`/`DF` (:52-59); the
  IPC fastpath missed an ASID check on RISC-V and x86 (:155-164); no I-cache flush on untyped reuse on Arm and
  RISC-V (:175-182); AArch64 frames without Read are now execute-never (:194-199). Interface: `seL4_VCPUReg_ACTLR`
  removed and VCPU register numbers changed, a binary break (:258-259, :334-337); `KernelAArch64SErrorIgnore` ON by
  default (:291-293); no 5 ms idle timer IRQ on MCS (:214-215); x86 kernels may link with LLD (:232); exynos5250,
  exynos4, hikey and apq8064 removed (:322-325).

## Objects and sizes

| log2 bytes (libsel4 constant) | aarch64 | riscv64 | x86_64 |
|---|---|---|---|
| CNode slot `seL4_SlotBits` | 5 | 5 | 5 |
| TCB `seL4_TCBBits` | 11 (12 with HW debug API) | 11 (10 without FPU) | 11 (12 if XSAVE area ≥ 832 B) |
| Endpoint; Notification (MCS) | 4; 5 (6) | 4; 5 (6) | 4; 5 (6) |
| MCS Reply; SchedContext minimum | 5; 7 | 5; 7 | 5; 7 |
| Page table; VSpace root | 12; 12 `seL4_ARM_VSpaceObject` (13 at EL2 with 40-bit PAs) | 12; a page table | 12; 12 `seL4_X64_PML4Object` |
| Frames | 12, 21, 30 | 12, 21, 30 | 12, 21, 30 |
| `seL4_NumASIDPoolsBits` | 7 | 7 | 3 |
| Untyped min; max | 4; 47 | 4; 38 | 4; 47 |

From `libsel4/sel4_arch_include/<arch>/sel4/sel4_arch/constants.h`; IPC buffer 2^10 on all three. Retype's
`size_bits`: CNode = log2 *slots* (bytes 2^(n+5)), Untyped and SchedContext = log2 bytes, ignored otherwise. A
SchedContext = 128-byte core with the 2 minimum refills + 16 bytes per extra refill: `seL4_MaxExtraRefills(7)` = 0,
`(8)` = 8 (`libsel4/include/sel4/constants.h:86-111`). Limits: 120 message words and 3 caps per message, 256
objects per Retype, priorities 0–255.

## Capabilities and CSpaces

- **Lookup**: a CSpace is a guarded page table of CNodes. A CNode cap carries radix (log2 slots), guard and guard
  size; resolution matches the guard against the top remaining CPtr bits, indexes with the next radix bits and
  continues through CNode caps until `depth` bits are used (manual §3.3). System calls resolve CPtrs at full word
  depth; CNode methods take `(root, index, depth)` so that a slot holding a CNode cap can itself be named. The root
  task's CNode has radix `KernelRootCNodeSizeBits` (12) and a zero guard of 64 − 12 = 52 bits
  (`src/kernel/boot.c:275-288`): **CPtr n is slot n**, at depth `seL4_WordBits`.
- Verified (`02_cspace`): a 2^4-slot child CNode without guard is addressed as `(child, 3, 4)`; depth 64 there gives
  `seL4_FailedLookup` (60 bits unresolved); `seL4_CNode_Mutate` with `seL4_CNode_CapData_new(0, 60).words[0]` (guard
  0 of size 60) makes plain slot numbers at depth 64 work. CPtr `1 << 63` fails the root CNode's guard:
  `seL4_GuardMismatch`, 64 bits left (`06_faults`).
- **Rights** Read, Write, Grant, GrantReply (`seL4_CapRights_new(grantReply, grant, read, write)`). Endpoint: Write
  sends, Read receives, Grant lets caps travel, GrantReply suffices for a Call's reply; notification: Write signals,
  Read waits; frame: rights of the mapping. Copy/Mint silently drop rights the source lacks (manual §3.1.4).
- **Badges**: Mint badges only an unbadged endpoint or notification cap; re-badging → `seL4_IllegalOperation`
  ("Mutated cap would be invalid": `src/object/cnode.c:181-185`, `src/object/objecttype.c:402-414`; verified).
  Badge 0 = unbadged. Badges are how servers tell clients apart: the kernel never says who sent.
- **CNode methods**: Copy, Mint (fewer rights + badge or CNode guard), Move, Mutate (move + new CNode guard; it
  cannot badge, so on endpoint and notification caps it always fails: `objecttype.c:402-414`), Rotate, Delete,
  Revoke, CancelBadgedSends, classic SaveCaller. Errors (verified): destination occupied → DeleteFirst
  (`cnode.c:93-97`), empty source → FailedLookup (`cnode.c:106-112`), destination depth 0 → RangeError.
- **Derivation tree**: copies and mints are children of their source; Revoke deletes all descendants but not the
  cap itself (verified: 3 badged copies in the root CNode, 2 copies in a child CNode); deleting the last cap destroys
  the object; long deletes and revokes are preemptible and restart transparently.
- `seL4_DebugCapIdentify` returns the kernel's cap tag (`include/arch/arm/arch/64/mode/object/structures.bf:150`):
  0 null, 2 untyped, 4 endpoint, 6 notification, 8 reply, 10 CNode, 12 TCB, 14 IRQ control, 16 IRQ handler,
  20 domain, MCS 22 SchedContext and 24 SchedControl; architecture caps have odd tags.

**`seL4_Untyped_Retype(untyped, type, size_bits, root, node_index, node_depth, node_offset, num_objects)`**
- `node_depth` 0 means `root` itself is the destination CNode (`src/object/untyped.c:113`): in the root task
  `(seL4_CapInitThreadCNode, 0, 0, slot, n)`; 1–256 objects into consecutive empty slots (`:144`).
- **Watermark**: one free index per untyped. Each object goes at the free index aligned up to its own size, the
  padding is lost (`:225`): allocate large objects first. The index restarts at 0 only when the untyped has **no
  children**, clearing the used part in 256-byte chunks with preemption points (`:182-190`, `:234-271`): memory comes
  back only after every child is gone, usually by Revoke on the untyped. No free lists to corrupt or to prove correct.
- **Device untyped** (`isDevice`) yields only frames and smaller untypeds and is never zeroed (`:215-221`).
- Verified (`02_cspace`): a 4 KiB untyped holds one 2^7-slot CNode, then an endpoint gets `seL4_NotEnoughMemory`;
  after Revoke on the untyped it fits; an endpoint from device untyped → `seL4_InvalidArgument`, a frame works.

## System calls and IPC

| Syscall | classic | MCS | Notes |
|---|---|---|---|
| Call | −1 | −1 | send, wait for the reply; MCS lends the caller's SC to a passive server |
| ReplyRecv | −2 | −2 | reply, then receive (MCS: with a Reply cap) |
| Send, NBSend | −3, −4 | −5, −6 | rendezvous, no kernel buffering: NBSend is dropped when no receiver waits |
| Recv, NBRecv | −5, −8 | −7, −8 | MCS: with a Reply cap |
| Reply | −6 | — | MCS: `seL4_Send(reply_cap, info)` |
| Yield | −7 | −11 | MCS: gives up the rest of the head refill (`src/api/syscall.c:546-560`) |
| NBSendRecv, NBSendWait | — | −3, −4 | send and receive in one system call |
| Wait, NBWait | — | −9, −10 | no Reply object: no reply path, no donation |

Numbers: `libsel4/include/api/syscall.xml:11-35`; the debug and benchmark syscalls follow and shift too.
`seL4_Signal` is a Send with an empty message, classic `seL4_Wait` a Recv, `seL4_Poll` an NBRecv/NBWait
(`libsel4/arch_include/arm/sel4/arch/syscalls.h:70-73`, `:806-820`). NBSend dropping its message: verified, `03_ipc`.

| Registers | cap in, badge out | message info | MR0–MR3 | MCS reply cap | syscall number |
|---|---|---|---|---|---|
| aarch64 | x0 | x1 | x2–x5 | x6 | x7 |
| riscv64 | a0 | a1 | a2–a5 | a6 | a7 |
| x86_64 | rdi | rsi | r10, r8, r9, r15 | r12 | rdx |

- **Message** = `seL4_MessageInfo_t` (label 52 bits, capsUnwrapped 3, extraCaps 2, length 7;
  `libsel4/mode_include/64/sel4/shared_types.bf:11-16`) + up to 120 message registers. MR0–MR3 travel in CPU
  registers, the rest through both threads' IPC buffers (verified with 30 words, `03_ipc`). The libsel4 stubs copy
  MR0–MR3 between buffer and registers around the trap; **receive stubs store the received MR0–MR3 into the IPC
  buffer** (`libsel4/arch_include/arm/sel4/arch/syscalls.h:77-100`): read results before the next system call.
- **IPC buffer**: 1 KiB, aligned to its size, inside the frame given to `TCB_Configure`/`SetIPCBuffer`. The kernel
  reaches it through that frame cap plus the address's page offset (`src/arch/arm/64/kernel/vspace.c:712-735`), not
  through the thread's mapping: map that frame at that address yourself. Device frames are refused; a read-only
  frame serves only for sending; without a buffer, messages are cut to 4 words.
- **Errors** reach the caller only through Call: the reply's label is the `seL4_Error`, details in the MRs
  (`src/api/syscall.c:369-374`); Send, NBSend and Signal just do nothing (verified: a Signal through a read-only
  notification cap, `02_cspace`). An empty slot is an error, `seL4_InvalidCapability` (`objecttype.c:642-646`;
  verified, `06_faults`); a CPtr that does not resolve is a cap fault for the blocking Call, Send and Signal
  (`src/api/syscall.c:321-330`, `:568-590`) and silently ignored for NBSend.
- **Capability transfer**: the invoked endpoint cap needs Grant, else only the data arrives (verified: through a
  Write + GrantReply cap, extraCaps 0). Before receiving, the receiver names one empty slot with
  `seL4_SetCapReceivePath(cnode, index, depth)`. A cap to the endpoint the message travels through is
  **unwrapped**: its badge arrives in `caps_or_badges[i]` with bit i of capsUnwrapped set (verified, badge 0x77).
- **Replies, classic**: Call leaves a single-use reply cap in the receiver's TCB; Reply/ReplyRecv consume it, the
  next Recv on an endpoint deletes it unused (`src/api/syscall.c:489-491`); keep it with `seL4_CNode_SaveCaller`.
- **Replies, MCS**: the receiver passes a Reply object (`seL4_ReplyObject`) to Recv/ReplyRecv/NBRecv/NBSendRecv; it
  records the caller and the SC lent along the call chain; reply with `seL4_Send(reply, info)` or ReplyRecv.
  Receiving again on a Reply object whose caller still waits prints "Reply object already has unexecuted reply!" and
  cancels that caller, which ends Inactive (`src/object/endpoint.c:147-155`; seen with Microkit's monitor).
- **Fastpath** (`KernelFastpath`, default ON): Call and ReplyRecv with ≤ 4 MRs, no caps, a receiver already waiting,
  Grant or GrantReply, same domain, valid VSpace and ASID, on MCS a passive receiver (`src/fastpath/fastpath.c`).

## Notifications

- One word of bits. Signal ORs the badge of the cap used into it (`src/object/notification.c:183-188`) or hands it
  to one waiter; Wait blocks while the word is 0, else returns and clears it; Poll never blocks. Signals coalesce,
  nothing counts (verified, `04_notifications`: badges 0x1, 0x2, 0x4 → Poll 0x7, Poll again 0, three Signals of 0x2
  → 0x2); a lower-priority thread's Signal wakes a Wait (verified). Interrupts arrive the same way.
- **Bound notification** (`seL4_TCB_BindNotification`, one per thread; a second → IllegalOperation, verified): a
  Signal also ends the thread's Recv on any endpoint and sets only the badge register (`notification.c:61-73`), so
  keep endpoint and notification badges in disjoint bits (verified: `04_notifications` gives endpoint badges the top
  bit; the server collected 0x30 while waiting on its endpoint). A thread blocked in Call is not woken, the signal
  stays pending (`notification.c:120-131`); only the bound thread may Wait on it (`src/api/syscall.c:496-507`).

## Threads (TCBs)

The recipe of `ex_thread_start` in `sel4_ex.h` (verified in `03_ipc` … `07_mcs`, all their configurations):
1. Retype a TCB; map a 4 KiB frame for its IPC buffer.
2. Classic: `seL4_TCB_Configure(tcb, fault_ep, cspace, 0, vspace, 0, buf_vaddr, buf_frame)`, then
   `seL4_TCB_SetPriority(tcb, seL4_CapInitThreadTCB, prio)`. MCS: Configure has no fault endpoint
   (`seL4_TCB_Configure(tcb, cspace, 0, vspace, 0, buf_vaddr, buf_frame)`); retype a SchedContext, configure it with
   `seL4_SchedControl_ConfigureFlags`, then `seL4_TCB_SetSchedParams(tcb, authority, mcp, prio, sc, fault_ep)`.
3. `seL4_TCB_WriteRegisters(tcb, 0 /* resume */, 0, n, &regs)` with pc, sp and the argument register (x0/a0/rdi);
   on RISC-V also copy `gp` (linker relaxation addresses globals through it); on x86-64 `rsp` = stack top − 8, as
   if a call had pushed a return address (16-byte ABI alignment).
4. TLS: `sel4runtime_write_tls_image`, set the thread's `__sel4_ipc_buffer` (libsel4 finds the IPC buffer through
   it), then `seL4_TCB_SetTLSBase`: **after** WriteRegisters, because `seL4_UserContext` includes the TLS register
   (`tpidr_el0`, `tp`, `fs_base`) and writing all registers resets it.
5. `seL4_TCB_Resume`.

New TCBs have priority 0, MCP 0 and the creator's domain (`src/object/objecttype.c:517-542`); an authority grants
priorities and MCPs only up to its own MCP; the root task has priority = MCP = 255 (`src/kernel/boot.c:536-538`).
Helper threads must not call `printf` (musl's stdio belongs to the root thread, no locks set up); integer-only
threads save FPU switching with `seL4_TCB_SetFlags(tcb, 0, seL4_TCBFlag_fpuDisabled)`; a root task or thread has
nothing to return to: end with `seL4_TCB_Suspend` on itself.

## Faults

The kernel turns a fault into a message to the thread's handler, sent as if the thread had called it, and resumes
the thread when the handler replies: what to do (map, skip, emulate, kill) is user-level policy.
- **Handler, classic**: `fault_ep` is a CPtr looked up in the *faulting thread's* CSpace when the fault happens and
  must name an endpoint cap with Write and Grant or GrantReply, else a double fault
  (`src/kernel/faulthandler.c:66-101`). **MCS**: `SetSpace`/`SetSchedParams` check those rights at once and copy the
  cap into the TCB (`src/object/tcb.c:1084-1097`, `:1740`, `:1873`), so deleting your copy later changes nothing;
  timeouts go to a cap set with `seL4_TCB_SetTimeoutEndpoint`. No handler: a printing kernel reports "… while trying
  to handle:" with a stack dump, and the thread goes Inactive (`faulthandler.c:146-173`).
- **Labels** (compare `seL4_Fault_*` names): CapFault 1, UnknownSyscall 2, UserException 3, DebugException 4 (HW
  debug API), VMFault 5 classic / **6 MCS**, Timeout 5 (MCS), Arm hypervisor faults after them.
- **Message registers**: VMFault `seL4_VMFault_IP`, `_Addr`, `_PrefetchFault`, `_FSR`; CapFault `seL4_CapFault_IP`,
  `_Addr`, `_InRecvPhase`, `_LookupFailureType`, `_BitsLeft`, …; UserException `_FaultIP`, `_SP`, flags (not on
  RISC-V), `_Number`, `_Code`; Timeout `seL4_Timeout_Data` (the SC's badge), `seL4_Timeout_Consumed` (µs).
- **Replies** (`src/api/faults.c:115-187`, `src/kernel/thread.c:173-182`): VMFault and CapFault restart the faulting
  instruction or system call whatever the reply holds. UserException and UnknownSyscall replies write their MRs to
  the registers in the fault message's order (`seL4_UserException_*`, `seL4_UnknownSyscall_*`), Timeout replies in
  `seL4_TimeoutReply_*` order (`src/machine/registerset.c:9-15`); the thread resumes only on label 0.

Observed (verified, `06_faults`, all six configurations):

| | aarch64 | riscv64 | x86_64 |
|---|---|---|---|
| VMFault FSR, read of an unmapped page | ESR 0x92000005 | 5 (load access fault) | 0x4 (user read, not present) |
| UserException number; bytes to skip | 0x2000000 (`udf #0`); 4 | 2 (`unimp` = c.unimp); 2 | 6 (#UD, `ud2`); 2 |

- RISC-V reports page faults as access faults 5/7/1 for load/store/fetch (`src/arch/riscv/kernel/vspace.c:417-438`).
- Call on an empty slot → `seL4_InvalidCapability`, no fault. Wait on an empty slot → CapFault in the receive phase
  (`seL4_MissingCapability`): the handler minted a notification into the slot, signalled it and replied, and the
  rerun Wait returned 0x99. Call through `1 << 63` → CapFault in the send phase, `seL4_GuardMismatch`.

## Scheduling

**Classic**: fixed priorities 0–255, the highest runnable thread runs, equal priorities round-robin on a periodic
tick: `KernelTimerTickMS` 2 × `KernelTimeSlice` 5 = 10 ms (`config.cmake:153-156`, `src/kernel/thread.c:676-700`).
Priority is the only control over time, so a busy high-priority thread starves everything below it.

**Domains** (`KernelNumDomains`, default 1): a cyclic schedule of time slots; only the current domain's threads run
(temporal isolation between partitions; see sel4-verification for the information-flow proofs). Boot leaves one
entry, domain 0 for the maximum duration (`src/kernel/boot.c:632-634`); since 15.0.0 user level calls
`seL4_DomainSet_ScheduleConfigure(seL4_CapDomain, index, domain, duration)` per entry, then
`seL4_DomainSet_ScheduleSetStart(seL4_CapDomain, index)`, which switches at once (`src/object/domain.c:120-127`), and
`seL4_DomainSet_Set(seL4_CapDomain, domain, tcb)`. Durations: kernel ticks (classic), timer ticks (MCS). No SMP with
domains (`config.cmake:197-198`). MCS ends a slot at the first timer event after its time is used up and drops the
overrun (`include/kernel/thread.h:234-247`, `src/kernel/thread.c:326-339`; seen with Microkit, sel4-microkit).

**MCS** (`KernelIsMCS`): a thread runs only with a scheduling context (SC) that has budget left; priority still
decides who runs. The root task's SC (`seL4_CapInitThreadSC`) is round robin with `KernelBootThreadTimeSlice` 5 ms;
`bootinfo->schedcontrol` holds one SchedControl cap per core.
- `seL4_SchedControl_ConfigureFlags(sched_control, sc, budget_us, period_us, extra_refills, badge, flags)`:
  RangeError below `MIN_BUDGET` = 2 × kernel WCET × `KernelWcetScale` (WCET 10 µs on qemu-arm-virt, RISC-V, x86: so
  20 µs), above `MAX_PERIOD_US`, for budget > period or extra_refills > max − 2 (`src/object/schedcontrol.c:79-169`,
  `include/kernel/sporadic.h:34-48`). `seL4_SchedControl_Configure` = the same with flags 0.
- budget == period → **round robin**: 2 refills, internal period 0, always refillable (`schedcontrol.c:35-40`).
  Otherwise a sporadic server with `extra_refills + 2` refills: (budget, period) is an upper bound on CPU time, not
  a guarantee; there is no admission test (manual §6.1.8).
- **Why refills matter**: the kernel stops a thread at the timer interrupt after its budget is gone, charges the
  overrun to whole head refills (`src/kernel/sporadic.c:255-291`), splits the rest (`:307-348`) and schedules each
  used piece one period later; when the refill buffer is full it **delays the tail** to merge (`:213-238`), losing
  bandwidth. Verified (aarch64-mcs probe on the Mac, 4 and 12 ms per 20 ms): 0 extra refills → 3.5 and 11.4 ms
  per period (B/A 3.25); 8 extra refills (what a 2^8-byte SC holds) → 3.97 and 12.06 (B/A 3.03).
- `07_mcs` shares (A 4 ms, B 12 ms per 20 ms at priority 200; the root task at 100 gets the rest), µs per period
  A/B/root in the final runs: Jetson 3999/11999/4004 (aarch64-mcs) and 3999/11998/4005 (riscv64-mcs); x86-64 PC
  3990/11990/4127, 3999/11996/4110 and 4001/12055/4326 (x86_64-mcs); Mac 3996/11956/4111 and 4109/12175/4446, varying by
  a few per cent between Mac runs (millisecond timer, see QEMU). B/A 2.9-3.0 everywhere (verified on three hosts).
- `seL4_SchedContext_Consumed(sc)` returns µs since the previous query and resets it
  (`src/object/schedcontext.c:416-426`). It counts **committed** time only: the running SC's current stretch is
  committed when the kernel switches or charges SCs (`include/kernel/thread.h:124-150`), so your own SC lags.
- **Passive servers**: a server without SC that waits with a Reply object gets the caller's SC with each Call and
  returns it with the reply (`src/object/reply.c:35-51`): the client pays, the server needs no budget. In `07_mcs` the
  server signals readiness and waits in one call (`seL4_NBSendRecv`), the root task unbinds the server's SC, and a Call
  then consumed 0 µs of it; bound again, the same work consumed about 1 ms of its own on the x86-64 PC, 1.5 ms on the
  Mac and 3.9-4.0 ms on the Jetson, whose QEMU emulates more slowly (verified). Unbind refuses the current thread's SC
  (`src/object/schedcontext.c:285-289`). An SC bound to a notification is lent to a passive waiter on Signal and taken
  back when it next blocks in a receive (`notification.c:36-44`, `include/object/notification.h:25-38`).
- **Timeout faults**: only for a non-round-robin SC whose thread has a timeout endpoint (`src/kernel/thread.c:657-674`);
  otherwise the thread waits for its refill. In `07_mcs` (1 ms per 100 ms, SC badge 0x7) a fault reports the budget plus
  the timer interrupt's lateness, and the kernel charges that overrun to the next refill
  (`src/kernel/sporadic.c:255-348`): on the x86-64 PC (x86_64-mcs) 1398 then 742 µs ≈ (1000 − 398) × 1.23, the timer
  being ~23 % late (see QEMU); on the Jetson 1031-1037 then 1010-1014 µs; on the Mac 1510-1530 then 1586-1658 µs, where
  the 1.5 ms timer steps dominate (verified).
- Tickless: the kernel programs the earliest of head-refill end, domain end and release-queue head, minus the
  timer's precision (`src/kernel/thread.c:605-630`), so consumed time can fall a little below the budget.

## Interrupts

- `seL4_CapIRQControl` issues one IRQHandler cap per line: `seL4_IRQControl_Get`, `GetTrigger` (Arm, RISC-V),
  `GetIOAPIC`/`GetMSI` (x86, user level picks the vector); a second Get for an active line → RevokeFirst
  (`src/object/interrupt.c:50-52`). `seL4_IRQHandler_SetNotification` needs a Write notification cap, whose badge is
  what the driver's Wait returns; `seL4_IRQHandler_Ack` re-enables the line.
- On an interrupt the kernel signals, masks the line until Ack except on RISC-V and GICv3, and always acknowledges
  the controller (`src/object/interrupt.c:200-279`). There the pending PLIC claim, or the GICv3 interrupt left
  active after its priority drop (split EOI), holds the line, and Ack completes or deactivates it (`:134-165`,
  `include/arch/arm/arch/machine/gic_v3.h:342-370`). On QEMU's RISC-V `virt` board the claim is completed at once
  because of a QEMU bug (`src/arch/riscv/machine/hardware.c:107-112`). Drivers: sel4-microkit, sel4-sddf.

## Virtual memory

- **AArch64** (4 levels): `seL4_ARM_VSpaceObject` → `seL4_ARM_PageTableObject` at every lower level (one type since
  13.0.0) → frames `seL4_ARM_SmallPageObject` / `LargePageObject` / `HugePageObject` (4 KiB, 2 MiB, 1 GiB);
  attributes `seL4_ARM_PageCacheable` 1, `seL4_ARM_ExecuteNever` 4, default 3 (device memory: without Cacheable).
  With `KernelArmHypervisorSupport` (on in the verified AArch64 configuration) seL4 runs at EL2, VSpaces are stage-2
  tables (manual §6.4.1), and 40-bit PAs give a 3-level walk with a 1024-entry root (aarch64 `constants.h:204-214`).
- **RISC-V 64** (Sv39, 3 levels): the root is a `seL4_RISCV_PageTableObject` like every level; frames
  `seL4_RISCV_4K_Page` / `Mega_Page` / `Giga_Page`; attribute `seL4_RISCV_ExecuteNever` 1; no cache invocations.
- **x86_64** (4 levels): `seL4_X64_PML4Object` → `seL4_X86_PDPTObject` → `seL4_X86_PageDirectoryObject` →
  `seL4_X86_PageTableObject`, each with its own `…_Map`; frames `seL4_X86_4K`, `seL4_X86_LargePageObject`,
  `seL4_X64_HugePageObject`; attributes are an enumeration (`seL4_X86_WriteBack` 0 = default, …, `CacheDisabled` 2).
- The kernel never creates paging structures. `Page_Map` fails with `seL4_FailedLookup`, and
  `seL4_MappingFailedLookupLevel()` (MR2, `#include <sel4/sel4_arch/mapping.h>`) gives the address bits still
  untranslated where the walk stopped: 39, 30 or 21 = the 1 GiB-, 2 MiB- or 4 KiB-entry table is missing
  (`SEL4_MAPPING_LOOKUP_NO_PDPT`/`_NO_PD`/`_NO_PT`); create it, map it, retry (`ex_map` in `sel4_ex.h`). Verified
  (`05_mapping`, all six configurations): at 0x40000000 the map failed with 30, then 21, then succeeded.
- A VSpace needs an ASID (`seL4_ARM/RISCV/X86_ASIDPool_Assign`) before anything maps; new pools come from
  `seL4_CapASIDControl` + a 4 KiB untyped (`MakePool`); seL4 ASIDs are not hardware ASIDs.
- **One frame cap, one mapping**: the same cap at a second address → `seL4_InvalidArgument` ("map frame into
  multiple addresses" on all three); `CNode_Copy` the cap to map the frame again with its own rights. Verified
  (`05_mapping`): a read-only alias sees the writes; unaligned vaddr → `seL4_AlignmentError`; RAM frames read 0; a
  2 MiB page takes a page-directory-level entry with no page table below; Unmap keeps the contents.
- Write-only requests map kernel-only (AArch64: "Attempted to make unsupported write only mapping",
  `src/arch/arm/64/kernel/vspace.c:171-191`); since 17.0.0 frames whose cap lacks Read are execute-never on AArch64
  (`:792`). Arm cache maintenance: `seL4_ARM_Page_Clean_Data`, `…_Invalidate_Data`, `…_CleanInvalidate_Data`,
  `…_Unify_Instruction` (frame offsets) or `seL4_ARM_VSpace_*` (address ranges). Top of user space:
  `seL4_UserVSpaceTop` (inclusive, 16.0.0); the deprecated `seL4_UserTop` is inclusive only on AArch64.

## Boot

- The kernel builds the root task from an ELF image: a TCB (priority = MCP = 255, domain 0; MCS: a round-robin SC
  of `seL4_MinSchedContextBits`), a CNode of 2^`KernelRootCNodeSizeBits` slots, a VSpace with the image, IPC buffer
  and boot-info frame mapped, and the boot-info address in the cap register (x0/a0/rdi) (`src/kernel/boot.c:528-553`);
  no stack (sel4runtime's start code provides one: sel4-userland).
- Initial slots, fixed since 13.0.0, absent caps null (`libsel4/include/sel4/bootinfo_types.h:15-32`): 0 null,
  1 `seL4_CapInitThreadTCB`, 2 `seL4_CapInitThreadCNode`, 3 `seL4_CapInitThreadVSpace`, 4 `seL4_CapIRQControl`,
  5 `seL4_CapASIDControl`, 6 `seL4_CapInitThreadASIDPool`, 7 `seL4_CapIOPortControl` (x86), 8 `seL4_CapIOSpace`
  (x86 IOMMU), 9 `seL4_CapBootInfoFrame`, 10 `seL4_CapInitThreadIPCBuffer`, 11 `seL4_CapDomain`, 12/13 Arm SMMU
  SID/CB control, 14 `seL4_CapInitThreadSC` (MCS), 15 `seL4_CapSMC` (Arm).
- `seL4_BootInfo`: `nodeID`, `numNodes`, `ipcBuffer`, `empty` (free slots), `untyped` + `untypedList[]` (`paddr`,
  `sizeBits`, `isDevice`; ≤ `KernelMaxNumBootinfoUntypedCaps` = 230), `initThreadCNodeSizeBits`, MCS `schedcontrol`,
  extra chunks (device tree, x86 ACPI RSDP, TSC frequency). Verified (`01_root_task`, QEMU with 1 GiB / 3 GiB / 512 MiB,
  the same on the three hosts): aarch64 51 untypeds (22 device), 1046010 KiB RAM, largest 2^28, free slots [113, 4096);
  riscv64 63 (23 device), 3143212 KiB, largest 2^30, from 124; x86_64 94 (65 device), 520774 KiB, largest 2^27, from
  134. aarch64-mcs and riscv64-mcs differed: 53 and 65 untypeds on both Linux hosts, 55 and 64 on the Mac. A debug
  kernel keeps the absolute paths of its source files in `.rodata` (assertion messages), so its size depends on the
  build folder: with the Mac's longer path the aarch64-mcs kernel image ended 8 KiB later, 8 KiB less RAM became
  untyped, and it split into different power-of-two pieces (verified with the images' program headers). Read counts and
  free slots from boot info; never hard-code them.
- Loading: on Arm and RISC-V the seL4_tools **elfloader** carries kernel, root task and DTB in a CPIO archive, sets
  up the kernel's first page tables, starts secondary cores and jumps to the kernel (on RISC-V on top of OpenSBI;
  `seL4_tools:elfloader-tool/README.md:8-31`).
  x86 boots by **multiboot**: the kernel objcopied to `elf32-i386` for QEMU's `-kernel`
  (`seL4_tools:cmake-tool/helpers/rootserver.cmake:45`), the root task as first module (`-initrd`; else "Expect at
  least one boot module", `src/arch/x86/kernel/boot_sys.c:531`). Printing kernels end boot with "Booting all
  finished, dropped to user space" (verified).

## Debug and benchmark system calls

| Call | Needs | Does |
|---|---|---|
| `seL4_DebugPutChar(c)`, `seL4_DebugPutString(s)` | `CONFIG_PRINTING` | kernel console output |
| `seL4_DebugDumpScheduler()` | printing + debug build | table of all threads |
| `seL4_DebugHalt()`, `seL4_DebugSnapshot()` | `CONFIG_DEBUG_BUILD` | halt the system; dump all caps as capDL |
| `seL4_DebugCapIdentify(cptr)` | debug build | kernel cap tag of the slot (see above) |
| `seL4_DebugNameThread(tcb, name)` | debug build | names in fault reports; halts on a non-TCB cap |
| `seL4_DebugGetThreadAffinity(tcb)`, `seL4_DebugSendIPI(core, irq)` | debug build + SMP | affinity (16.0.0); SGI |
| `seL4_DebugRun(fn, arg)` | `KernelDangerousCodeInjection` | runs a user function in kernel mode |
| `seL4_Benchmark*` | `KernelBenchmarks` ≠ none | null syscall, cache flush, log buffer, utilisation |

All use the "unknown syscall" path: a number the kernel does not know becomes an UnknownSyscall fault
(`src/api/syscall.c:97-260`). Debug kernels call new threads "child of: 'rootserver'" until named (verified).

## Configuration that matters

| Option (`config.cmake`) | Default | Effect |
|---|---|---|
| `KernelIsMCS` | OFF | MCS kernel; its option text still says "not verified" (:7-8), see sel4-verification |
| `KernelVerificationBuild` | ON | forbids debug build, printing, benchmarks, … (:216-248) |
| `KernelDebugBuild`, `KernelPrinting` | ON, = debug (OFF under verification) | asserts, debug syscalls, console |
| `KernelRootCNodeSizeBits` | 12 | 4096 root slots (sel4test uses 13, the tutorials 16) |
| `KernelNumPriorities`, `KernelNumDomains` | 256, 1 | `KernelNumDomainSchedules` 100 when domains > 1 |
| `KernelMaxNumNodes` | 1 | SMP cores, only with a single domain (:197-198) |
| `KernelTimerTickMS`, `KernelTimeSlice` | 2, 5 | classic only (:153-156) |
| `KernelBootThreadTimeSlice`, `KernelWcetScale` | 5 ms, 1 | MCS: root SC; raise the WCET scale for slow simulators |

Verified configurations (`configs/*_verified.cmake`; details in sel4-verification): AARCH64 = tx2 with
`KernelArmHypervisorSupport` ON, 16 domains, printing off, one core, fastpath, SMC calls allowed
(`configs/include/AARCH64_verified_include.cmake:12-26`); RISCV64 = hifive plus `KernelBinaryVerificationBuild`,
root CNode 2^19, no F/D extensions; X64 = pc99, root CNode 2^19; AARCH64_MCS and RISCV64_MCS add `KernelIsMCS` and
`KernelStaticMaxPeriodUs` = 1 h (default 0: derived); most Arm and RISC-V boards have their own file. A verification
build is not by itself a verified kernel (`config.cmake:216-222`).

## Running under QEMU

- `qemu-arm-virt`/`qemu-riscv-virt` kernels take their DTB from the QEMU installed at configure time. Boot like the
  generated `simulate` script (sel4-userland): `-nographic`; x86 adds `-serial mon:stdio`, the 32-bit kernel ELF as
  `-kernel`, the root task as `-initrd`; riscv64 built with `UseRiscVOpenSBI=OFF` needs no `-bios none` (verified).
- seL4 never exits, and QEMU blocks SIGALRM and drains it through a signalfd without acting on it
  (`QEMU:util/main-loop.c`, `qemu_signal_init`): `alarm()`-based limits such as `perl -e 'alarm 60; exec @ARGV'`
  never stop it. Supervise QEMU: watch the console for the pass or fail text, then kill its process group with
  SIGTERM/SIGKILL (the examples' `qemu_run.py`).
- **x86_64 MCS gets no timer interrupts when QEMU runs on a non-x86-64 computer** (verified on the Mac; the Jetson
  prints the same ratio 0). There QEMU's TSC counts host nanoseconds (`cpu_get_host_ticks` has no AArch64 branch,
  `QEMU:include/qemu/timer.h`), like its local-APIC timer (`QEMU:hw/intc/apic_common.c:143-157`): both 1 GHz. The
  MCS kernel, lacking the TSC-deadline CPUID bit, computes TSC MHz × 1000 / APIC kHz = 999000 / 1000360 = **0**
  ("Apic Khz 1000360, TSC Mhz 999, ratio 0": `src/arch/x86/kernel/apic.c:54-67`), takes 0 for TSC-deadline mode
  and writes the `IA32_TSC_DEADLINE` MSR (`setDeadline`, `include/arch/x86/arch/machine/timer.h:63-73`), which TCG
  ignores (`QEMU:target/i386/tcg/system/misc_helper.c`, `helper_wrmsr`; `+tsc-deadline` is refused). Examples that
  need no timer pass; `07_mcs` is skipped. x86-64 hosts ("Apic Khz 999950, TSC Mhz 3685, ratio 3"): the truncated
  ratio makes each timer interrupt ~23 % late; overruns are charged, so shares stay right (verified).
- **QEMU on macOS waits for timers in whole milliseconds**: without `ppoll` it calls `g_poll` with the timeout
  rounded up to ms (`QEMU:util/qemu-timer.c:303-348`; Linux builds use `ppoll` in ns with 1 ns timer slack). Timer
  events came in ~1.5 ms steps on the Mac, 20–60 µs late on the Jetson, 60–210 µs late on the x86-64 PC (verified):
  on the Mac, MCS budgets and domain slots are quantised (a 1 ms budget reports ~1.53 ms).

## Pitfalls (verified unless marked)

1. Bare sel4runtime + musl: `printf` jumps to address 0, because musl calls through `__sysinfo` and nothing sets it;
   set it in a constructor to a `sel4_vsyscall` that sends write/writev to `seL4_DebugPutChar` (`01_root_task`).
2. Receive stubs overwrite MR0–MR3 in the IPC buffer: copy fault and reply MRs right after the call (source).
3. `seL4_MappingFailedLookupLevel()` needs `#include <sel4/sel4_arch/mapping.h>` on AArch64; libsel4 has no `BIT()`.
4. Root CNode operations need depth `seL4_WordBits`; other CNodes need depth = radix unless a guard fills the rest.
5. Badges are set once (Mint of an unbadged cap); badge 0 means none; Mutate cannot badge (source).
6. A Call through a cap without Grant and GrantReply, or (MCS) to a receiver without a Reply object, is delivered
   and the caller stays Inactive forever (source: `src/object/endpoint.c:92-123`); only Call reports errors.
7. Classic: a Recv destroys an unsaved reply cap. MCS: one Reply object serves one caller at a time (source).
8. Object-type, fault-label and syscall numbers differ between classic and MCS; `KernelVerificationBuild` (default
   ON) removes printing and the debug syscalls (source).
9. New threads have priority 0: below a busy root task (255) they run only when it blocks (source).
10. MCS: a 2^`seL4_MinSchedContextBits` SC has no extra refills and loses bandwidth on overruns: retype 2^8.
11. MCS: Consumed lags for the running SC; timeout faults need budget < period and a timeout endpoint (source).
12. x86_64 MCS under QEMU on a non-x86-64 computer has no timer; QEMU on macOS has ~1.5 ms timer resolution.
13. The untyped list and the first free slot change with the kernel image's size, which for debug kernels depends
    on the build folder (embedded source paths): read boot info, never hard-code untyped or slot numbers.

## Old code → 17.0.0

| Old | Now | Since |
|---|---|---|
| `seL4_ARM_PageDirectoryObject`, `…PageUpperDirectoryObject` | `seL4_ARM_PageTableObject` at every level | 13.0.0 |
| `seL4_ARM_PageDirectory_Map` etc. | `seL4_ARM_PageTable_Map`; old names in `<sel4/sel4_arch/deprecated.h>` | 13.0.0 |
| `seL4_CapInitThreadPD`; `seL4_AsyncEndpointObject` | `seL4_CapInitThreadVSpace`; `seL4_NotificationObject` | alias |
| `seL4_TimeoutMsg`; SCs of `seL4_MinSchedContextBits` with extra refills | `seL4_Timeout_Msg`; size 8 | 13.0.0 |
| configuration-dependent root slots; `BI_FRAME_SIZE_BITS` | 16 fixed slots; `seL4_BootInfoFrameBits` | 13.0.0 |
| `ENABLE_SMP_SUPPORT`; `HAVE_AUTOCONF` | `CONFIG_ENABLE_SMP_SUPPORT`; removed | 13.0.0 |
| FPU switched lazily on fault | `seL4_TCB_SetFlags(tcb, 0, seL4_TCBFlag_fpuDisabled)` (integer-only threads) | 14.0.0 |
| compile-time `domain_schedule.c` | `seL4_DomainSet_ScheduleConfigure` + `ScheduleSetStart` | 15.0.0 |
| `seL4_UserTop` | `seL4_UserVSpaceTop` (inclusive) | 16.0.0 |
| `seL4_VCPUReg_ACTLR`, old VCPU register numbers | removed; rebuild VMMs | 17.0.0 |

## Examples (each ends with OK)

Each is a CMake root task (shared `root-task.cmake`; `sel4_ex.h` holds printf, a bump allocator over the largest RAM
untyped, mapping with missing levels added, and thread start) built with clang/lld from conda-forge and run with `make
run CONFIG=<config>` inside the examples' Pixi environment; it passes on `<name>: OK` and fails on `FAILED:` or a kernel
fault report. `01_root_task` … `06_faults` run in all six configurations (aarch64, aarch64-mcs, riscv64, riscv64-mcs,
x86_64, x86_64-mcs) and passed in all of them on the three hosts; `07_mcs` runs in the three MCS ones (x86_64-mcs only
on x86-64 computers: elsewhere `UNSUPPORTED`, skipped). One run, CMake build included: 4-5 s on the x86-64 PC, 14-16 s
on the Mac, 17-20 s on the Jetson; QEMU itself 0.6-1.6 s.

- `01_root_task` — boot info, the untyped list, Retype of a notification, Mint with badge 0x2a, Signal, Poll, printf.
- `02_cspace` — CNode operations and their errors, rights, a guarded child CNode, untyped accounting, device untyped.
- `03_ipc` — Call/Recv/ReplyRecv, badges, MRs in registers and IPC buffers, capability transfer (Grant, receive
  path, unwrapping), Send and NBSend, classic reply cap vs MCS Reply object.
- `04_notifications` — OR-ing and coalescing, Poll and Wait, a lower-priority signaller, a bound notification.
- `05_mapping` — missing paging levels, zeroed frames, one mapping per cap, a read-only copy, alignment, 2 MiB, Unmap.
- `06_faults` — a VM fault repaired, a user exception skipped, Call on an empty slot, cap faults in both phases.
- `07_mcs` — budget/period shares measured with `SchedContext_Consumed`, a passive server, timeout faults.
