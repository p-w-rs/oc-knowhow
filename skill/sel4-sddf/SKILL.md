---
name: sel4-sddf
description: Device drivers and systems on seL4 the au-ts way — sDDF 0.7.0 at implementation depth (drivers, virtualisers, copiers and clients as Microkit PDs, priorities rising toward the device, zero-copy regions, lock-free SPSC queues and the shared-flag signalling protocol that avoids lost wake-ups, network/serial/block/timer protocols, drivers per board), sdfgen metaprograms and config blobs patched into ELF sections, building sDDF's examples outside the tree, QEMU arguments and CI checks, what runs where (serial, timer, block with a GPT disk, echo server with slirp and host round trips), LionsOS 0.4.0 and libvmm 0.2.0 (VMs on Microkit; why it needs SDK 2.3.0), version coupling and pitfalls. Load before writing or porting a driver, building an sDDF or LionsOS system, or running Linux in a VM on seL4; sel4-microkit covers PDs and the SDF.
---

# sDDF, LionsOS and libvmm: drivers and systems on Microkit

Pinned and validated: **sDDF 0.7.0** (19 Aug 2026, commit 650ace5d) with its design document "sDDF Release 0.7"
(70 pages), built and run on **Microkit SDK 2.4.0** (seL4 17.0.0; sDDF's README names SDK 2.3.0), **sdfgen 0.35.0**
(PyPI), clang/lld/llvm-tools 23 and dtc from conda-forge, QEMU 11.1.3 with user-mode networking (slirp). LionsOS 0.4.0
(21 Aug 2026) and libvmm 0.2.0 (19 Aug 2026) are described from their sources and probes (see their sections).
"(verified)" = reproduced by this skill's examples, which build sDDF's own example systems with sDDF's Makefiles and
check them like sDDF's CI and more, on qemu_virt_aarch64, qemu_virt_riscv64 and x86_64_generic, run on an Apple
silicon Mac, an x86-64 PC (Linux) and a Jetson AGX Orin (Linux aarch64); two combinations are skipped by design (end of
this skill). Library ids: `sel4-sddf-source` (code, docs/, Spin and GenMC models), `sel4-sddf-design-0-7-0` (the design
document; "design §N p.M" below are its sections and PDF pages), `sel4-lionsos-source`, `sel4-lionsos25-heiser`,
`sel4-libvmm-source`, `sel4-libvmm-manual-0-2-0`, `sel4-pancake-drivers25-zhao` (verified drivers),
`sel4-microkit-source`.
Related: **sel4-microkit** (PDs, channels, SDF, the tool), **sel4** (kernel API: notifications, IRQs, MCS),
**sel4-verification** (what is proved; drivers and virtualisers are trusted today).

## The model and why

A device is a state machine with control (MMIO registers, uncached), notification (an IRQ, delivered as a seL4
notification), data and metadata (DMA buffers and descriptors) interfaces (design §3 p.11-13). sDDF splits the work over
Microkit PDs:

- **driver**: only translates the device's protocol to the device class's protocol; never maps client data; one driver
  PD per device ("sole purpose … is hardware abstraction", design §4 p.16).
- **virtualiser** (one per direction: Tx, Rx, or request/response): multiplexes clients, gives each "the illusion of
  exclusively owning the device", translates client offsets to I/O addresses, does cache maintenance (design §4.3.2
  p.24-25). Drivers and virtualisers stay small enough to verify; policy lives in clients.
- **client** (an application or OS server), optionally behind a **copier** that copies data between a shared data
  region and a client's own when clients must not share buffers (isolation costs one copy: ~64 % more CPU at low load,
  27 % at high load in the 5-PD vs 2-PD comparison, design §10.2.2 p.58).
- Priorities rise toward the device: client < virtualiser < driver (design §4.3.3 p.26), so the component closer to
  the hardware preempts and queues drain toward clients; in the examples the serial driver is 200, its virtualisers
  199, clients 1.
- All components are active (own scheduling context) in 0.7.0; simple devices (GPIO, PWM, sensors) are passive PDs
  called by PPC (design §4.1 p.17; ch.9 p.55). Status: networking "tested and evaluated, stable"; serial, I2C,
  storage, graphics, audio "still in a preliminary state" (design §5.1.3 p.34, ch.9 p.55).

Data flows **zero-copy** through shared regions: queues carry buffer references (offsets or I/O addresses), and a
buffer is owned by whoever's queue references it ("a buffer can at any time be referenced by at most one queue",
design §4.2.3 p.21-22). Performance (i.MX8MM, 1 GbE, UDP echo through lwIP): the 2-PD system reaches wire speed at
~60 % CPU, Linux saturates its CPU around 600 Mb/s (design ch.10 p.56-58).

## Queues and the signalling protocol

Queues are lock-free single-producer single-consumer rings in shared memory; head and tail indices run freely and are
reduced modulo the capacity. The producer writes the entry, then a release barrier, then bumps `tail` (the ownership
hand-over); the consumer reads the entry, then bumps `head` (design listings 4.1-4.2 p.21-22). Network:
`net_buff_desc_t { u64 io_or_offset; u16 len; u8 oid:6 }`, `net_queue_t { u16 tail; u16 head; u32 consumer_signalled;
entries[] }`, a free and an active queue per direction, `NET_BUFFER_SIZE` 2048 (`sddf: include/sddf/network/queue.h`).
Serial: `serial_queue_t { u32 tail; u32 head; u32 producer_signalled }` plus a character data region, with
acquire/release accessors (`sddf: include/sddf/serial/queue.h`). Block: request and response queues of `blk_req_t
{code READ|WRITE|FLUSH|BARRIER, io_or_offset, block_number, count, id}` / `blk_resp_t {status, success_count, id}`,
4 KiB transfers, out-of-order completion (`sddf: include/sddf/blk/queue.h`). Timer: no queues — clients PPC the
passive timer driver (`sddf_timer_set_timeout(ch, ns)`, `sddf_timer_time_now(ch)`) and timeouts arrive as
notifications (`sddf: include/sddf/timer/client.h`).

Why a protocol: notifying unconditionally after every enqueue schedules neighbours that cannot make progress; a flag in
the queue says "notify me". Phases: process the queue; when you cannot continue, set the flag (request a signal), then
re-check the queue; notify the neighbour only if its flag is set, and clear it (cancel) when you do
(`docs/developing.md`, "Signalling protocol"). The re-check after setting the flag and a pair of sequentially
consistent fences (one after the producer's flag store, one in the consumer's check) prevent the lost wake-up where
both sides decide not to signal; the deadlock freedom was model-checked with Spin (`examples/echo_server/models`) and,
for the serial queues under weak memory, with GenMC (`sddf: include/sddf/serial/queue.h:451-547`; CHANGES 0.7.0).
On a uniprocessor build the network queues omit the release fence (`include/sddf/network/queue.h:133-215`): a single
core already orders the accesses.

## Code layout, drivers and the metaprogram

- `drivers/<class>/<device>/` (with a `config.json` naming the device-tree `compatible`s), `<class>/components/`
  (virtualisers, copiers, ARP, VSwitch), `include/sddf/<class>/` (queue, protocol, config structs), `network/
  lib_sddf_lwip` + vendored lwIP 2.2.1, `util/` (printf, cache, fences, a minimal libc), `tools/make/` (board and
  toolchain snippets), `tools/meta/board.py` (board table for the metaprograms), `dts/` (17 boards), `examples/`.
- QEMU drivers: serial `arm` (PL011) / `ns16550a` (RISC-V virt) / `pc99` (COM1 port I/O); timer `arm` (generic timer,
  exported to user level by the SDK's virt kernels) / `goldfish` RTC / `tsc_hpet`; network and block `virtio/mmio`
  (ARM, RISC-V) and `virtio/pci` (x86, slots hard-coded at 0x2 and 0x3) (`sddf: tools/make/board/*.mk`).
- Configuration is generated, not written: a Python **metaprogram** per system (`meta.py`) uses **sdfgen**
  (`SystemDescription(arch, paddr_top)`, `ProtectionDomain(name, elf, priority=…)`, `MemoryRegion`, `Map`, `Channel`,
  `Sddf.Serial(sdf, dt_node, driver, virt_tx, virt_rx=…)` / `Sddf.Timer` / `Sddf.Blk` / `Sddf.Net`, `.add_client()`,
  `.connect()`, `.serialise_config(dir)`, `sdf.render()`), reads the board's device tree to find devices, and writes the
  `.system` file plus one binary config blob per component (`serial_driver_config.data`,
  `serial_driver_device_resources.data`, `serial_client_client0.data`, …). The Makefile then injects each blob into a
  reserved ELF section with `llvm-objcopy --update-section .serial_driver_config=… serial_driver.elf` before running the
  Microkit tool; components check a magic number at start-up (`sddf: examples/serial/serial.mk`). sDDF does not use
  Microkit's setvar for its configuration.
- sdfgen 0.35.0 is a Zig core with C and Python bindings; its wheels cover CPython 3.9-3.14 on Linux x86-64/aarch64 and
  macOS 14+ only; sDDF's `board.py` asserts version 0.35 (verified).

## Building and running sDDF's examples

Each example's Makefile copies `<example>.mk` into `BUILD_DIR` and runs there, so the source tree stays clean:
`make -C sddf/examples/<ex> BUILD_DIR=<abs dir> MICROKIT_SDK=<sdk> MICROKIT_BOARD=<board> MICROKIT_CONFIG=debug
TOOLCHAIN=clang` (TOOLCHAIN=gcc also works where a GCC exists). Needs make, clang, ld.lld, llvm-objcopy, dtc (non-x86),
Python with sdfgen; the Zig build was removed in 0.7.0. QEMU arguments come from the board snippet: AArch64 `-machine
virt,virtualization=on -cpu cortex-a53 -m size=2G -serial mon:stdio -global virtio-mmio.force-legacy=false -device
loader,file=loader.img,addr=0x70000000,cpu-num=0`; virtio devices on explicit buses (`bus=virtio-mmio-bus.0` net, `.1`
block) because QEMU's bus assignment changes between versions; x86 `-machine q35 -kernel sel4_32.elf -initrd loader.img
-cpu qemu64,+fsgsbase,+pdpe1gb,+pcid,+invpcid,+xsave,+xsaves,+xsaveopt`.

What the examples showed (verified):

| Example | What is checked | Result |
|---|---|---|
| serial | CI's sequence; typed digits echoed in each client's colour; ctrl-\ 1 switches input | all boards and hosts |
| timer | six 1-s timeouts 1 s ± 5 % apart (CI's rule) | deviation ≤ 0.35 % (Linux), ~1.1 % (Mac) |
| blk | CI's lines; the client sees only its partition; the data is on the disk image | all boards and hosts |
| echo_server | DHCP for both lwIP clients; UDP and TCP echoes from the host | see below |

Echo round trips through QEMU's forwarded ports (median UDP RTT / 64 KiB TCP): x86-64 PC 0.4-0.6 ms / 5-7 ms; Mac
1.8-3.2 ms / 15-40 ms; Jetson (aarch64 guest) 13-29 ms / 270-360 ms. Explanations behind the outliers:

- x86 DHCP takes ~7.8 s: lwIP runs RFC 5227 address conflict detection after the ACK (three probes 1-2 s apart, then
  two announcements 2 s apart; pcap shows five ARP packets per client) and sDDF's echo_server disables it only for QEMU
  ARM and RISC-V (`examples/echo_server/include/lwip/lwipopts.h:14-21`) (verified by packet capture).
- The x86 timer driver logs "TIMER DRIVER|ERROR: Cannot detect or use TSC frequency, expect performance degradation.":
  sDDF trusts the TSC only on an Intel CPU with an invariant TSC and CPUID leaf 0x15, and QEMU's qemu64 model is an AMD
  CPU without them, so time reads go to the HPET by PPC (`util/arch_timestamp_counter.c:53-172`). Harmless.
- On a computer that is not x86-64, QEMU gives the x86-64 MCS kernel no timer interrupts (see sel4): the timer example
  still works (the HPET interrupts), but the echo server's network driver has a sporadic budget (100 µs every 400 µs)
  that is only refilled on kernel entries, so DHCP took 9-113 s there (varying from run to run) — skipped there.
- On the Jetson (aarch64 Linux) the riscv64 guest loses the echo server's traffic: the network driver runs only in
  bursts tens of seconds apart (pcap); `-rtc clock=vm` and `-accel tcg,thread=single` change nothing, `-icount
  shift=auto` helps partly; the same system passes as an aarch64 guest there and as riscv64 on the Mac and the x86-64
  PC. Cause not found — skipped on aarch64 Linux.
- Disks: sDDF's `tools/mkvirtdisk` needs fdisk and mkfs.fat/mkfs.ext4 (not on conda-forge); the block example needs
  no file system, only an MBR or GPT whose partitions start on 4 KiB boundaries; this skill's tool writes a GPT image.
  A read-back mismatch is only logged ("CLIENT|ERROR: basic: mismatch …") and the client still prints "successfully
  finished!", so check for the error line.

## Writing a driver or a client

Follow an existing driver of the same class: map the device's registers through the generated device resources, keep
the queue handles, process in `notified()`: drain the device or queue, then register interest (set the flag and
re-check), notify only when the neighbour's flag asks for it, acknowledge the IRQ after draining (deferred variants
when replying in the same handler). Use `sddf_notify`, `sddf_irq_ack`, `sddf_deferred_*`, `sddf_ppcall`, the OS
abstraction that maps to libmicrokit (`include/microkit/os/sddf.h`; a non-Microkit "extern" variant exists). Add the
`compatible` to the driver's `config.json`, the device to `board.py`, and a `meta.py` connection. Pancake versions of
the serial drivers exist and the Tx virtualiser has been verified, outside the release, to be merged into sDDF
(lionsos.org "Status and roadmap", read 30 Nov 2026); 0.7.0 has no Pancake sources, and its drivers, virtualisers and
copiers are trusted (design §8.1 p.53).

## LionsOS 0.4.0

A modular OS of Microkit PDs and libraries for embedded and cyber-physical systems, "designed to be formally
verifiable"; all I/O through sDDF, VMs through libvmm, composed per system by sdfgen metaprograms
(`lionsos: README.md`). 0.4.0 targets Microkit 2.3.0, sDDF 0.7.0, libvmm 0.2.0, MicroPython 1.26.1; new: a POSIX
library (files and sockets), a firewall example, a WebAssembly example (WAMR), MicroPython I2C and networking, musl
instead of sDDF's minimal libc; examples kitty (point-of-sale reference system), webserver (MicroPython + microdot over
NFS), fileio (FAT on virtio-blk), firewall, vmm (Odroid-C4 passthrough). Building any example needs its git submodules
(sddf, libvmm, musllibc, micropython + micropython-lib, libnfs, libmicrokitco, …; empty in the release tarball), a
musl build, a host C compiler for MicroPython's mpy-cross, and either mkfs.fat (fileio) or user networking plus an NFS
server (kitty, webserver); CI only builds them. Not probed here. The roadmap names LionsOS 0.5.0 with sDDF 0.8.0 and
libvmm 0.3.0 for the end of 2026 and "Acacia", a composition tool to replace sdfgen (lionsos.org, read 30 Nov 2026).

## libvmm 0.2.0: virtual machines

A library for a VMM PD that runs guests as Microkit `<virtual_machine>` children: guest RAM is a memory region mapped
into the VMM and at its guest-physical address in the VM; devices are passed through (mapped, IRQs injected by the VMM)
or emulated (the VMM handles the VM faults). API: `guest_init`, `linux_setup_images` (copies kernel, DTB and initrd to
guest RAM), `virq_register_passthrough`/`virq_inject`, `guest_start(kernel_pc, dtb, initrd)`, and in `fault()`
`fault_handle(child, msg)` then reply to resume (`libvmm: include/libvmm/guest.h`, `virq.h`, `examples/simple/vmm.c`).
AArch64 (GICv2/v3 virtualisation, multiple vCPUs via PSCI, at most 4 unless changed) and x86-64 (VT-x only, so KVM on an
Intel Linux host; one vCPU; OVMF for EFI guests); RISC-V "in progress"; virtIO console, block and net backed by sDDF
(`libvmm: docs/MANUAL.md`, `CHANGES.md`). Guest images (Linux 7.1, Buildroot) are downloaded by make.

libvmm 0.2.0 does **not** work with Microkit SDK 2.4.0 (verified by probe): it fails to compile (`seL4_VCPUReg_ACTLR`,
removed in seL4 17); with those lines removed the guest dies at once ("failed to handle sysreg 64 exception … VCPU
fault": seL4 17 traps EL1 debug, PMU and implementation-defined registers that the VMM must now emulate). With SDK
2.3.0 the `simple` example boots Linux 7.1 to a root shell in ~4 s on QEMU AArch64 (probe). Use SDK 2.3.0 until
libvmm 0.3.0.

## Version coupling (Nov 2026)

| sDDF | LionsOS | libvmm | Microkit SDK | sdfgen |
|---|---|---|---|---|
| 0.7.0 | 0.4.0 | 0.2.0 | 2.3.0 (seL4 16); sDDF's examples also run on 2.4.0 | 0.35.0 |

sDDF's README names SDK 2.3.0; its serial, timer, blk and echo_server examples built and ran on 2.4.0 here. libvmm 0.2.0
needs 2.3.0 (below). rust-microkit-demo pins sdfgen 0.34.0.

sDDF 0.7.0 changes: Microkit 2.3.0, x86-64 baseline (serial, timer, net, blk), SMP, VSwitch, GPT, NVMe (experimental),
ns16550a as RISC-V default console, HPET/TSC timer, Zig build removed, Python ≥ 3.10, sdfgen 0.35, I2C protocol
rewritten, custom minimal libc, `-O2` default (`sddf: CHANGES.md`).

## Pitfalls (verified unless marked)

- sdfgen 0.35.0 has macOS wheels only for macOS 14+: a Pixi workspace must declare the platform
  `{ platform = "osx-arm64", macos = "14.0" }` or the solver looks for macOS 13 wheels and fails.
- sdfgen prints "info: failed to open sDDF driver directory 'drivers/gpio': error.FileNotFound" on every run: harmless.
- Rebuilding a component ELF without re-running the metaprogram and objcopy step leaves an empty config section; the
  component then fails its magic check (an assertion) at start-up.
- "<COMPONENT>|ERROR:" lines are not all failures (the x86 timer fallback); an assertion prints "Failed assertion '…'
  at <file>:<line>" and traps.
- Networking on QEMU needs a netdev: user-mode networking (slirp) for DHCP and forwarded ports, or a tap device.
- x86 DHCP waits ~7.8 s for lwIP's conflict detection; ARM and RISC-V builds turn it off for QEMU.
- libvmm 0.2.0 and LionsOS 0.4.0's vmm example need Microkit SDK 2.3.0 (seL4 16).

## Examples (each ends with OK)

`01_serial`, `02_timer`, `03_blk` and `04_echo_server` build sDDF 0.7.0's serial, timer, blk and echo_server examples
with sDDF's own Makefiles (Pixi environment `sddf`, with sdfgen) and boot them on qemu_virt_aarch64, qemu_virt_riscv64
and x86_64_generic. Checks: sDDF CI's expected output, plus the colour of each client's echo (serial), the 1-s spacing
of six timeouts (timer), the partition size and the written data in the disk image (blk), and real UDP and TCP round
trips from this computer to both clients through forwarded ports on 127.0.0.1 (echo_server). Skipped: `04_echo_server`
on x86_64_generic when the computer is not x86-64, and on qemu_virt_riscv64 when it is aarch64 Linux (see above). A run
takes 2-21 s including the build (QEMU itself 0.6-10 s).
