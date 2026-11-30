# Notifications: signal words, OR-ing badges and coalescing, Poll and Wait, waking a waiter from a lower-priority
# thread, and a notification bound to a thread that waits on an endpoint.
# runs: aarch64 aarch64-mcs riscv64 riscv64-mcs x86_64 x86_64-mcs
# timeout: 300
CHECKS := --expect 'then Poll: 0x7' --expect 'the signaller (priority 100) ran and signalled 0x8' \
  --expect 'it had collected 0x30' --expect 'notifications: OK'
include ../../common/sel4.mk
