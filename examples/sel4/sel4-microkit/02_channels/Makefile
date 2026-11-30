# Channels: a protected procedure call with arguments in message registers and data in a shared memory region,
# notifications that merge, per-PD channel ids and addresses written by the tool (setvar_id, setvar_vaddr).
# runs: qemu_virt_aarch64 qemu_virt_riscv64 x86_64_generic
# timeout: 120
SYSTEM := channels.system
PDS := client server
client_SRCS := client.c
server_SRCS := server.c
CHECKS := --expect 'server: init' --expect 'client: PPC returned' --expect 'client: notified(3) once' \
  --expect 'channels: OK'
include ../../common/microkit.mk
