# IPC through an endpoint: Call/Recv/ReplyRecv, badges, message registers in registers and in the IPC buffer,
# capability transfer (Grant, receive path, unwrapping), Send and NBSend; classic reply capability vs MCS Reply object.
# runs: aarch64 aarch64-mcs riscv64 riscv64-mcs x86_64 x86_64-mcs
# timeout: 300
CHECKS := --expect 'the server saw badge 0xa' --expect 'the server received it and signalled it' \
  --expect 'the NBSend was dropped' --expect 'ipc: OK'
include ../../common/sel4.mk
