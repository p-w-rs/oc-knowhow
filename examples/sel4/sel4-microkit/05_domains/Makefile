# The domain scheduler: a priority-1 PD gets its slot every round although a priority-254 PD in another domain never
# blocks; slot lengths measured with SchedContext_Consumed.
# runs: qemu_virt_aarch64 qemu_virt_riscv64 x86_64_generic
# timeout: 120
SYSTEM := domains.system
PDS := greedy modest
greedy_SRCS := greedy.c
modest_SRCS := modest.c
CHECKS := --expect 'modest: priority 1 in domain b' --expect 'modest: per round' --expect 'domains: OK'

# Domain slots end on timer interrupts. Microkit's kernel is always the MCS one, and on x86-64 QEMU delivers it no timer
# interrupts on computers that are not x86-64 (see sel4/07_mcs).
ifeq ($(CONFIG),x86_64_generic)
  ifneq ($(shell uname -m),x86_64)
    UNSUPPORTED := QEMU gives x86-64 MCS kernels no timer interrupts on this $(shell uname -m) computer
  endif
endif
include ../../common/microkit.mk
