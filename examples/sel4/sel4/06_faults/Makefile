# Faults and fault handlers: a VM fault repaired by mapping a frame, a user exception skipped by moving the
# instruction pointer, invoking an empty slot (an error, not a fault), cap faults in the receive and the send phase.
# runs: aarch64 aarch64-mcs riscv64 riscv64-mcs x86_64 x86_64-mcs
# timeout: 300
CHECKS := --expect 'faults: VMFault' --expect 'faults: UserException' --expect 'CapFault in the receive phase' \
  --expect 'CapFault in the send phase' --expect 'faults: OK'
include ../../common/sel4.mk
