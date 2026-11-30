# Faults: a parent PD handles its child's faults (skips an undefined instruction, restarts it after a VM fault, stops
# it after a write to a read-only page); a root PD's stack overflow is reported by the Microkit monitor.
# runs: qemu_virt_aarch64 qemu_virt_riscv64 x86_64_generic
# timeout: 120
SYSTEM := faults.system
PDS := supervisor worker crasher
supervisor_SRCS := supervisor.c
worker_SRCS := worker.c
crasher_SRCS := crasher.c
# The monitor's report for the crasher is expected; one for another PD fails the run
CHECKS := --allow 'MON|ERROR' --fail 'faulting PD: supervisor' --fail 'faulting PD: worker' \
  --expect 'MON|ERROR: faulting PD: crasher' --expect 'potential stack overflow' \
  --expect 'supervisor: UserException' --expect 'continued after the undefined instruction' --expect 'restart 2' \
  --expect 'worker: start 3' --expect 'faults: OK'
include ../../common/microkit.mk
