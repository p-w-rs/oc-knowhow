---
name: sel4-microkit
description: The seL4 Microkit 2.4.0 at expert level — protection domains and their event loop, what each libmicrokit call does in seL4 terms, the system description file in full (PD attributes, memory regions and maps, channels with ids, pp and setvar_id, ARM/RISC-V and x86 IOAPIC/MSI interrupts, I/O ports, cspace cap sharing, child PDs, VMs, domains), how the tool builds a capDL spec and checks it by emulating boot, the monitor's fault reports, passive servers and who pays for their time, PPC rules, restarting children, the domain scheduler, drivers in a PD, Rust PDs with rust-sel4 v6 and stable Rust, the tool's error messages, SDK boards and configurations, QEMU, version coupling and pitfalls. Load before writing, building or debugging a Microkit system; sel4 covers the kernel API, sel4-sddf drivers/LionsOS/VMs, sel4-userland builds without Microkit.
---

# seL4 Microkit: static systems of protection domains

Pinned and validated: **Microkit 2.4.0** (30 Oct 2026; SDK built on **seL4 17.0.0**, MCS kernel), its tool, libmicrokit
and monitor; **rust-sel4 v6.0.0** (commit c819c27b) for Rust PDs; QEMU 11.1.3; clang/lld 23 from conda-forge.
"(verified)" = reproduced by this skill's examples (or a recorded probe) on the boards qemu_virt_aarch64,
qemu_virt_riscv64 and x86_64_generic, run on an Apple silicon Mac, an x86-64 PC (Linux) and a Jetson AGX Orin (Linux
aarch64) — all eight examples pass on all three computers, except that an x86-64 MCS kernel gets no timer interrupts
from QEMU on a computer that is not x86-64 (05_domains x86_64_generic is skipped there; see the sel4 skill).
Library ids: `sel4-microkit-source` (tool, libmicrokit, monitor, loader, SDK examples, the manual's LaTeX/Markdown
sources), `sel4-manual-17-0-0` (the kernel API underneath), `sel4-rust-source` (rust-sel4 v6.0.0), `sel4-capdl-source`,
`sel4-microkit-verification24-weibel` (verifying PDs against their capabilities), `sel4-lionsos25-heiser`. The
Microkit user manual (49 pages) ships in the SDK as `doc/microkit_user_manual.pdf`.
Related: **sel4** (objects, IPC, faults, MCS, VSpace), **sel4-sddf** (device drivers, LionsOS, libvmm VMs),
**sel4-userland** (kernel builds, capDL, rust-sel4 root tasks), **sel4-verification** (what is and is not proved).

## The model, and why it is static

A Microkit system is a fixed set of **protection domains** (PDs: one address space, one thread, one scheduling
context, a CSpace the tool fills), **memory regions** mapped into them, **channels** between pairs of PDs (each a
notification path and optionally a protected-procedure-call path), **interrupts** delivered to PDs, optionally child
PDs and virtual machines. Everything is declared in an XML **system description file** (`.system`, "SDF"); the
`microkit` tool turns it into a capDL specification, packs it with the kernel, the capDL initialiser, the monitor and
the PD ELFs into one boot image, and nothing is created at run time. Why: the system's authority graph is then a build
artefact that can be reviewed (report.txt), checked by the tool (it emulates the kernel's boot and the initialiser's
allocations on ARM/RISC-V, so "if the tool produces a valid image, there should be no errors upon initialising the
system", manual §10), and reasoned about formally; PDs are single-threaded and event-driven, so their code is small.

Boot (ARM/RISC-V): the **loader** (`loader.img`, loaded at 0x70000000 on QEMU virt AArch64) copies kernel and initial
task to their physical addresses, sets up the MMU and interrupt controller and jumps to the kernel; the initial task is
rust-sel4's **sel4-capdl-initializer**, which creates every object from untyped memory, fills the CSpaces and VSpaces,
writes the PDs' registers and starts them (`INFO [sel4_capdl_initializer::initialize] Starting threads`); then the
**monitor** (priority 255, the fault handler of every PD without a parent) prints `MON|INFO: Microkit Monitor started!`.
x86-64: QEMU loads the 32-bit kernel `sel4_32.elf` with Multiboot and the image as a module.

## The event loop: what libmicrokit does

A C PD provides `void init(void)`, `void notified(microkit_channel ch)`, and if needed `microkit_msginfo
protected(microkit_channel ch, microkit_msginfo msg)` and `seL4_Bool fault(microkit_child child, microkit_msginfo msg,
microkit_msginfo *reply)`; the weak defaults print "<name> is missing the 'protected' entry point" and crash. `main`
runs constructors, `init()`, then `handler_loop()` (`microkit: libmicrokit/src/main.c:125-221`):

- First it acknowledges every IRQ channel once (a workaround for seL4 issue #1536).
- Then forever: if a PPC or fault is to be answered → `seL4_ReplyRecv(INPUT_CAP, reply, &badge, REPLY_CAP)` (after
  flushing a pending deferred signal with `seL4_Send`); else if a deferred signal is pending → `seL4_NBSendRecv(signal,
  …, INPUT_CAP, …)` (send and wait in one system call); else `seL4_Recv(INPUT_CAP, &badge, REPLY_CAP)`.
- The badge says what arrived: bit 63 = a PPC on channel `badge & 0x3f` → `protected()`, whose return value is the
  reply; bit 62 = a fault of child `badge & 0xff` → `fault()`, replied to only if it returns true; otherwise each set
  bit is a channel that signalled → `notified(i)` once per bit, lowest first.
- INPUT_CAP (slot 1) is the PD's endpoint when it needs one (it has children, a VM, or some channel end towards it has
  `pp="true"`), else its notification; the notification is always bound to the TCB, so notifications arrive through the
  endpoint receive too (`microkit: tool/microkit/src/capdl/builder.rs:829-853`).

Consequences (verified in 02_channels): signals merge — three `microkit_notify`s that arrive before the receiver runs
give one `notified()`; ids are per PD (the same channel can be 3 in one PD and 7 in the other). The calls:

| libmicrokit | seL4 underneath | Notes |
|---|---|---|
| `microkit_notify(ch)` | `seL4_Signal(10 + ch)` | badge = the receiver's channel bit |
| `microkit_ppcall(ch, msg)` | `seL4_Call(74 + ch, msg)` | blocks until the server's `protected()` returns |
| `microkit_irq_ack(ch)` | `seL4_IRQHandler_Ack(138 + ch)` | |
| `microkit_deferred_notify/irq_ack` | kept, sent with the next receive (`NBSendRecv`) | one per handler call |
| `microkit_pd_restart(child, pc)` | `seL4_TCB_WriteRegisters(202 + child, resume, pc only)` | memory and SP stay |
| `microkit_pd_stop/resume(child)` | `seL4_TCB_Suspend/Resume(202 + child)` | |
| `microkit_mr_set/get`, `microkit_msginfo_new(label, count)` | `seL4_SetMR/GetMR`, `seL4_MessageInfo_new` | |
| `microkit_cspace_root_slot_to_cptr(slot)` | `slot << (64 - 6)` | `<cspace>` caps; seL4_CapNull for slot 0 or ≥ 64 |
| `microkit_dbg_puts/putc/put8/put32` | `seL4_DebugPutChar` | debug config only; nothing in release/benchmark |

Every call checks `ch` against the tool-patched bitmasks (`microkit_notifications`, `microkit_pps`, `microkit_irqs`) and
prints "<name> microkit_notify: invalid channel given '<ch>'" instead of invoking an empty slot; a failed TCB
invocation ends in `microkit_internal_crash(err)`, which writes to address `err`, so the monitor's report shows the seL4
error code as the fault address (`microkit: libmicrokit/include/microkit.h:94-178`). `microkit_passive` (set for
`passive="true"`) is defined in libmicrokit but not declared in microkit.h: declare `extern _Bool microkit_passive;`.

CSpace layout (two levels since 2.3.0): root CNode of 64 slots, slot 0 = the "microkit" CNode (512 slots: 1 input,
3 own VSpace, 4 reply, 5 monitor EP (passive PDs), 10+ notify caps, 74+ PPC endpoints, 138+ IRQ handlers, 202+ child
TCBs, 266+ VM TCBs, 330+ vCPUs, 394+ I/O ports); `<cspace>` caps go to root slots 1..63. Address space: ELF linked at
0x200000 (`microkit.ld`), IPC buffer in the top page of user memory, a guard page, then the stack (`stack_size`, default
0x2000) below it; maps must lie below the stack (`microkit: tool/microkit/src/sel4.rs:538-590`).

## The system description file

```xml
<system>
  <memory_region name="shared" size="0x1000" />                <!-- optional phys_addr, page_size, prefill_* -->
  <protection_domain name="server" priority="200" passive="true" budget="1000" period="1000" stack_size="0x2000">
    <program_image path="server.elf" />
    <map mr="shared" vaddr="0x4000000" perms="rw" cached="true" setvar_vaddr="shared" />
    <irq irq="33" id="1" trigger="level" setvar_id="uart_irq" />   <!-- ARM/RISC-V -->
  </protection_domain>
  <protection_domain name="client" priority="100">
    <program_image path="client.elf" />
    <map mr="shared" vaddr="0x5000000" perms="rw" setvar_vaddr="shared" />
    <cspace> <cap_sc slot="1" pd="server" /> </cspace>          <!-- also cap_tcb, cap_vspace -->
  </protection_domain>
  <channel> <end pd="client" id="3" pp="true" setvar_id="server_ch" /> <end pd="server" id="7" /> </channel>
</system>
```

- `protection_domain`: `name`, `priority` (0-254, default 0; 255 is the monitor's), `budget`/`period` in µs (default
  budget 1000, period = budget → round robin), `passive`, `stack_size` (4 KiB multiple, 4 KiB-16 MiB), `cpu` (SMP
  configs), `domain`, `fpu` (RFC-18: false disables the FPU), `smc` (AArch64 SMC forwarding); a nested PD also has
  `id` (its child id) and `setvar_id` (`microkit: tool/microkit/src/sdf/pd_vm.rs:135-286`).
- `memory_region`: `size` (page multiple), `page_size` (4 KiB or 2 MiB; default the largest that fits every mapping),
  `phys_addr` (devices, DMA), `prefill_path` (file contents), `prefill_bootinfo` (x86 bootinfo items such as
  `x86_tsc_freq`). `map`: `perms` any of r, w, x but not write-only; `cached="false"` for device registers.
- `channel`: exactly two `end`s; `id` 0..61 per PD (bits 62 and 63 of the badge are the fault and PPC flags; the manual
  says "< 63", the tool rejects 62); `pp="true"` on the caller's end; `notify="false"` drops the notification path.
- `irq`: ARM/RISC-V `irq` (+ `trigger`, default level); x86 `ioapic` (default 0), `pin`, `vector` (required, 0..107),
  `trigger` (default level), `polarity` (default high; inverted before 2.3.0), or MSI `pcidev`, `handle`, `vector`.
  `ioport` (x86): `id`, `addr`, `size`, `setvar_id`, `setvar_addr` (`microkit: tool/microkit/src/sdf/pd_vm.rs:361-560`).
- `setvar_*` write values into named variables of the PD's ELF: the variable must exist once and be exactly a word
  ("setvar to non-word size symbol …"); an uninitialised global in .bss works because the tool loads segments at their
  memory size (`microkit: tool/microkit/src/elf.rs:349-363, 455-467`) (verified). Kinds: `setvar_vaddr`, `setvar_size`,
  `setvar_prefill_size` on maps, `setvar_id` on irqs/ioports/channel ends/children, `<setvar symbol=…
  region_paddr="mr"/>` for a physical address (the tool picks one on ARM/RISC-V; x86 needs `phys_addr`).
- `<cspace>` (2.3.0+): `cap_tcb`, `cap_sc`, `cap_vspace` of another PD (or itself) into this PD's root CNode, e.g. for a
  user-level scheduler. The tool accepts slots up to 127 and its report shows them, but the root CNode has 64 slots and
  the initialiser addresses it with 6 bits: slot 100 ends up in slot 36 at run time and
  `microkit_cspace_root_slot_to_cptr(100)` is seL4_CapNull (verified by probe): use slots 1..63.
- Children: a `protection_domain` nested in another, with `id`: the kernel sends its faults to the parent's endpoint
  (badge bit 62 | id) and the parent gets its TCB. `virtual_machine` (hypervisor configs) with `vcpu`s: the VMM PD
  handles the vCPU faults (see sel4-sddf for libvmm).
- `<domains>` + `<domain_schedule>` (2.3.0+, seL4 RFC-20): see below.

## The tool, the report and the image

`microkit <file>.system --search-path <dir> --board <b> --config <c> -o loader.img -r report.txt` (also
`--image-type binary|elf|uimage`, `--capdl-json`, `--viper-output`, `--override-kernel`). It parses the SDF (errors with
`file:line:column`), loads the ELFs, patches symbols, builds the capDL spec in Rust (no `.cdl` text), and on ARM/RISC-V
emulates the kernel's boot (memory list from `platform_gen.json`, untyped split like the kernel's) and the initialiser's
allocator, up to three iterations (`microkit: tool/microkit/src/build.rs:42-531`). So a system that does not fit fails
at build time on ARM/RISC-V ("ERROR: ran out of untypeds for allocating objects of size 2 MiB, still need to create 773
objects which requires 1.51 GiB of additional memory.") but only at boot on x86, where the initialiser panics with
"Error: ran out of untypeds … Out of untypeds." (verified, 08_sdf_errors and a probe). It prints `MICROKIT|CAPDL SPEC:
number of root objects = N, spec footprint = …`, the initial task's size and the image size. report.txt lists every
TCB (IP, SP, IPC buffer, priority, bound objects), every CNode slot with rights and badges, IRQs and kernel objects with
physical addresses: read it when a capability is not where you expect it.

## The monitor and faults

The monitor receives the faults of every root PD and of passive-PD bookkeeping. On a fault it prints `MON|ERROR:
received message 0x<label>  badge: …`, `MON|ERROR: faulting PD: <name>`, the registers, and a decoded fault: AArch64
`VMFault: ip=… fault_addr=… fsr=…` with the exception class and DFSC; RISC-V the scause text ("Store/AMO access
fault"); x86 the page-fault error code ("write to a non-present page at ring 3"); plus "potential stack overflow" when
the address is in the page below the stack (`microkit: monitor/src/main.c:621-860`). It never replies: the PD stays
blocked. When the monitor's next receive reuses its reply object, a debug kernel prints "Reply object already has
unexecuted reply!" and cancels the faulted PD's IPC, which leaves it Inactive (`seL4: src/object/endpoint.c:147-155`,
`include/object/reply.h:14-27`) (verified, 04_faults). Everything the monitor prints needs the debug configuration.

A parent handles its children's faults itself (verified, 04_faults, all three architectures): a user exception
(undefined instruction: AArch64 number 0x2000000, RISC-V 2, x86 6) is resumed past the instruction by returning true
with `*reply = microkit_msginfo_new(0, 1)` and MR0 = ip + length; a VM fault can be answered by
`microkit_pd_restart(child, 0x200000)` (then return false: restarting cancels the pending reply). Restart sets only the
PC: globals keep their values and the stack pointer is not reset, so each restart runs `init()` 96-128 bytes lower.
Write faulting code with `volatile`: clang deletes `*(int *)0 = 1` as undefined behaviour (the SDK's `hierarchy` example
hangs under clang -O3 for this reason).

## Scheduling: priorities, budgets, passive servers, domains

- A PPC may only go to a strictly higher priority (immediate priority ceiling: the server runs at once, PPCs cannot
  form cycles); equal priorities are rejected by the tool.
- Every PD has a scheduling context (MCS kernel): `budget` µs of CPU per `period`; budget = period (the default) is
  round robin. A thread that exhausts a budget smaller than its period waits for replenishment.
- **Passive** PDs: after `init()` libmicrokit sends a request to the monitor with `NBSendRecv` and waits; the monitor
  binds the PD's scheduling context to the PD's notification (`microkit: monitor/src/main.c:726-751`). From then on a
  PPC lends the caller's scheduling context, and a notification lends the one bound to the notification. But the first
  event after "is now passive!" still runs on the PD's own: the kernel takes a scheduling context back from a thread
  only when the thread next blocks in a receive (`seL4: include/object/notification.h:25-38`, `src/object/endpoint.c:
  170-171`), and a Call lends the caller's only to a thread without one (`endpoint.c:101`). Measured in
  03_passive_server: the server's own context was charged 0.8-8.3 ms (by computer and board) for the first call, 0 for
  the second, and again for the notification's work (verified on all three computers).
- **Domains** (seL4's domain scheduler, temporal partitioning): `<domains>` names domains (the monitor is always in
  domain 0, which must be in the schedule) and a cyclic `<domain_schedule>` of `<schedule_entry domain=…
  duration="2000 us"/>`; only threads of the current slot's domain run; priorities order threads within a domain. In
  05_domains a priority-254 PD spinning in domain a cannot starve a priority-1 PD in domain b (verified): per round
  5007-5046 µs vs the configured 5000 and 3010-3105 µs vs 3000 on Linux hosts; on the Mac 6088/3047, because QEMU there
  waits for timers in whole milliseconds and a slot ends at the first timer event after it is used up (the kernel does
  not carry the overrun to the next slot). Not in SMP configs; at most 16 domains and 100 entries in the SDK kernels.

## Drivers in a PD

A PD that owns a device maps its registers (`memory_region` with `phys_addr`, map with `cached="false"`; x86 port I/O
through `<ioport>`) and its interrupt (`<irq>`), and acknowledges the interrupt after draining the device: the kernel
masks a delivered interrupt until IRQHandler_Ack, except on RISC-V and with a GICv3 (`seL4: src/object/interrupt.c:
200-280`). 06_uart drives the console UART this way on all three boards (PL011 at 0x9000000 = GIC 33; 16550 at
0x10000000 = PLIC 10; COM1 0x3f8 = IOAPIC pin 4 vector 0) and echoes typed input (verified: 11 characters in one
interrupt). For real drivers use sDDF (sel4-sddf), which splits drivers from virtualisers and clients with shared-memory
queues.

## Rust protection domains (rust-sel4 v6.0.0)

Crate `sel4-microkit` (git only, not on crates.io; v6.0.0 matches seL4 17 and Microkit 2.4.0; older revisions fail on
seL4 17 headers, including the one Microkit 2.4.0's own `example/rust` pins). `#[protection_domain] fn init() -> impl
Handler`; `trait Handler { type Error; fn notified(&mut self, ChannelSet); fn protected(&mut self, Channel,
MessageInfo) -> Result<MessageInfo, _>; fn fault(…) }`; `Channel::new(i).notify()/.pp_call()/.irq_ack()`; `get_mr`,
`set_mr`; `var!(name: usize = 0)` and `memory_region_symbol!(name: *mut [u8], n = N)` declare setvar targets in .data;
`debug_println!` (debug config only) (`rust-sel4: crates/sel4-microkit/base/src/`). `notified` gets the whole set of
channels, not one call per channel. Building with stable Rust 1.100 from conda-forge works (verified, 07_rust, three
boards, three computers): `rust`, `rust-src`, `libclang` (bindgen over libsel4's headers), `RUSTC_BOOTSTRAP=1`,
`RUSTFLAGS=-Zunstable-options`, `-Z build-std=core,alloc,compiler_builtins -Z build-std-features=compiler-builtins-mem`,
`SEL4_INCLUDE_DIRS=<sdk>/board/<board>/<config>/include`, `--locked` with a committed Cargo.lock, targets
`aarch64-sel4-minimal`, `riscv64gc-sel4-minimal`, `x86_64-sel4-minimal` from rust-sel4's `support/targets` given by
**name** with `RUST_TARGET_PATH` (cargo 1.100 rejects a path to a .json target without `-Zjson-target-spec`). The
`*-sel4-microkit-minimal` targets with the `__sel4_ipc_buffer_obj` linker fragment are not needed since Microkit 2.3.0
(the tool places the IPC buffer). First build ~16-35 s with the dependency fetch; target folders ~370 MB per board.

## SDK, boards, configurations

The SDK (per host: macOS or Linux, x86-64 or arm64) holds `bin/microkit` and, per board and configuration,
`elf/{sel4.elf, loader.elf, monitor.elf, initialiser.elf}` (x86: `sel4_32.elf` too), `include/`, `lib/{libmicrokit.a,
microkit.ld}` and the kernel's JSON descriptions. 29 boards in 2.4.0, among them qemu_virt_aarch64 (EL2),
qemu_virt_aarch64_el1 (for KVM on AArch64 Linux hosts), qemu_virt_riscv64, x86_64_generic and x86_64_generic_vtx (needs
Intel VT-x, so KVM), odroidc4, maaxboard, imx8m*, zcu102, rpi4b/5b, star64, cheshire. Configurations: `debug` (kernel
printing, debug build, `KernelVerificationBuild` off, HardwareDebugAPI), `release` (nothing prints: loader, kernel,
monitor and `microkit_dbg_*` are silent), `benchmark` (utilisation tracking, PMU export), and `smp-*` variants. Every
SDK kernel is MCS (`KernelIsMCS`), with the domain scheduler compiled in (16 domains, 100 schedule entries) and
thread-local storage off for libsel4 (`microkit: build_sdk.py:40-80, 480-520`). A release build is not a "verified
kernel": its `gen_config.h` has MCS, the fastpath and `KernelVerificationBuild` (debug features off, nothing more),
on RISC-V also the F and D extensions, so no SDK kernel matches a proved configuration (see sel4-verification).

QEMU (the manual's command lines): AArch64 `qemu-system-aarch64 -machine virt,virtualization=on -cpu cortex-a53 -m
size=2G -nographic -serial mon:stdio -device loader,file=loader.img,addr=0x70000000,cpu-num=0`; RISC-V `-machine virt
-kernel loader.img` (QEMU's OpenSBI starts it); x86-64 `-cpu qemu64,+fsgsbase,+pdpe1gb,+xsaveopt,+xsave -kernel
sel4_32.elf -initrd loader.img` (a 64-bit kernel ELF gives "Cannot load x86-64 image, give a 32bit one."). On a
computer that is not x86-64 the x86-64 MCS kernel gets no timer interrupts from QEMU ("Apic Khz …, TSC Mhz 999,
ratio 0"): PDs run, but budgets, periods, timeouts and domain slots never end (sel4 skill).

## Version coupling (Nov 2026)

| Microkit | seL4 | rust-sel4 | sDDF | LionsOS | libvmm |
|---|---|---|---|---|---|
| 2.4.0 (30 Oct 2026) | 17.0.0 | v6.0.0 | 0.7.0 built and ran on it (documented for 2.3.0) | 0.4.0 targets 2.3.0 | 0.2.0 needs 2.3.0 |
| 2.3.0 | 16.0.0 | v5.0.0 | 0.7.0 | 0.4.0 | 0.2.0 |

2.4.0 changes: seL4 17 (VM API changes: `seL4_VCPUReg_ACTLR` removed, more guest system registers trap), reply
capabilities lose grant-reply, child PDs no longer get the parent's fault endpoint. 2.3.0: IOMMU on by default for x86
(DMA needs `<io_address_space>`), IOAPIC polarity inverted, vCPU default core = the VMM's, IPC buffer placed by the
tool, `fpu`, `<cspace>`, domains, EL1 boards, `microkit_pd_resume`, deferred signals no longer lost when replying
(`microkit: CHANGES.md`).

## Pitfalls (verified unless marked)

- Release and benchmark configurations print nothing at all; debug a hang in `debug`.
- Channel ids are 0..61 and per PD; `notified(ch)` gets your own id for the channel.
- Signals merge: never count notifications; count the work in shared memory.
- Only one deferred signal per handler call (a second overwrites the first; by code reading).
- `<cspace>` slots ≥ 64 are accepted but land in `slot & 63` (probe); use 1..63.
- `setvar` targets must be word-sized; a 32-bit variable is rejected.
- The first event of a passive server still runs on its own scheduling context.
- `microkit_pd_restart` does not reset the stack pointer or memory; reinitialise state yourself.
- Faults of root PDs go to the monitor and are never answered; give a PD a parent if it should be restarted.
- An unused memory region only warns; a map over the ELF (0x200000) fails late with `Error: "ERROR: mapping MR …"`.
- x86-64 MCS + QEMU on Arm hosts: no timer interrupts; time-dependent behaviour cannot be tested there.
- `<vcpu cpu=… setvar_id=…>` are read from the `<virtual_machine>` element and so ignored per vCPU (cpu: probe;
  setvar_id: code reading; `microkit: tool/microkit/src/sdf/pd_vm.rs:896-898`).

## Examples (each ends with OK)

`01_hello` (the SDK's hello), `02_channels` (PPC with a shared page, merged notifications, per-PD ids and addresses from
setvar), `03_passive_server` (which scheduling context pays, measured with SchedContext_Consumed through `<cspace>`
capabilities), `04_faults` (a parent skipping an undefined instruction, restarting and stopping its child; a root PD's
stack overflow reported by the monitor), `05_domains` (temporal partitioning with the domain scheduler; x86_64_generic
needs an x86-64 computer), `06_uart` (a UART driver PD with its interrupt on all three boards), `07_rust` (a Rust server
PD and a C client; Pixi environment `rust`), `08_sdf_errors` (33 mistakes the tool rejects, 30-31 of them per board,
with their exact messages; nothing boots). Each builds its PDs with clang and the SDK's libmicrokit, runs the tool and
boots the image in QEMU for qemu_virt_aarch64, qemu_virt_riscv64 and x86_64_generic, in 1-3 s per board including the
build on all three computers (07_rust: 8-32 s with its Rust build).
