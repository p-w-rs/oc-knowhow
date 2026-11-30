# The Microkit SDK's hello example: one protection domain that prints from init().
# runs: qemu_virt_aarch64 qemu_virt_riscv64 x86_64_generic
# timeout: 120
SYSTEM := hello.system
PDS := hello
hello_SRCS := hello.c
CHECKS := --expect 'Microkit Monitor started' --expect 'hello, world'
include ../../common/microkit.mk
