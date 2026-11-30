# A passive server: which scheduling context pays for its work (the first call still runs on the server's own one,
# later calls on the caller's, notifications on the notification's), measured with SchedContext_Consumed through
# scheduling-context capabilities given to the client with <cspace>.
# runs: qemu_virt_aarch64 qemu_virt_riscv64 x86_64_generic
# timeout: 120
SYSTEM := passive.system
PDS := client server
client_SRCS := client.c
server_SRCS := server.c
CHECKS := --expect "PD 'server' is now passive!" --expect 'client: the server' --expect 'passive_server: OK'
include ../../common/microkit.mk
