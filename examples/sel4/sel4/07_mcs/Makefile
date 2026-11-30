# The MCS kernel: scheduling contexts (budget/period shares measured with SchedContext_Consumed), a passive server
# running on its caller's scheduling context, and timeout faults.
# runs: aarch64-mcs riscv64-mcs x86_64-mcs
# timeout: 300
CHECKS := --expect 'mcs: shares' --expect 'mcs: passive server' --expect 'mcs: timeout fault 2' --expect 'mcs: OK'

# x86-64 MCS needs timer interrupts, and QEMU delivers none to it on computers that are not x86-64: there QEMU's
# emulated TSC counts nanoseconds (1 GHz) like its local APIC timer, so seL4 measures a TSC/APIC ratio of 0, takes
# that for "TSC-deadline mode" and writes a deadline MSR that QEMU's emulation ignores.
ifeq ($(CONFIG),x86_64-mcs)
  ifneq ($(shell uname -m),x86_64)
    UNSUPPORTED := QEMU gives x86_64-mcs no timer interrupts on this $(shell uname -m) computer: it needs an x86-64 one
  endif
endif
include ../../common/sel4.mk
