# A UART driver in a protection domain: device registers in an uncached memory region (x86-64: I/O ports), the
# receive interrupt as a notification, drain-then-acknowledge. One system description per board.
# runs: qemu_virt_aarch64 qemu_virt_riscv64 x86_64_generic
# timeout: 120
SYSTEM = uart-$(CONFIG).system
PDS := uart
uart_SRCS := uart.c
CHECKS := --expect 'uart: ready' --send-after 'uart: ready' 'hello seL4\r' --expect 'HELLO SEL4' \
  --expect 'uart: received' --expect 'uart: OK'
include ../../common/microkit.mk
