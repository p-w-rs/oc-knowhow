# The smallest useful root task: boot info, untyped memory, Untyped_Retype, CNode_Mint with a badge, Signal and Poll.
# runs: aarch64 aarch64-mcs riscv64 riscv64-mcs x86_64 x86_64-mcs
# timeout: 300
CHECKS := --expect 'Booting all finished, dropped to user space' --expect 'polled badge 0x2a' --expect 'root task: OK'
include ../../common/sel4.mk
