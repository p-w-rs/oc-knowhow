# sDDF's serial example: a UART driver, a transmit and a receive virtualiser, and two clients sharing the console.
# Input goes to one client at a time (ctrl-\ then a client number switches); the transmit virtualiser colours each
# client's output (client 0 red, client 1 green). Checks as in sDDF's CI (ci/examples/serial.py).
# runs: qemu_virt_aarch64 qemu_virt_riscv64 x86_64_generic
# environment: sddf
# timeout: 300
SDDF_EXAMPLE := serial
RED_12 := \x1b[31m1\x1b[0m\x1b[31m2\x1b[0m
GREEN_12 := \x1b[32m1\x1b[0m\x1b[32m2\x1b[0m
CHECKS := --expect 'Begin input' --expect 'Please give me character!' --expect 'Please give me character!' \
  --send-after 'Please give me character!' '1234567890' --expect '$(RED_12)' \
  --expect 'client0 has received 10 characters so far!' \
  --send-after 'client0 has received 10 characters so far!' '\x1c1\r' \
  --expect 'VIRT_RX|LOG: switching to client 1' \
  --send-after 'VIRT_RX|LOG: switching to client 1' '1234567890' --expect '$(GREEN_12)' \
  --expect 'client1 has received 10 characters so far!'
include ../../common/sddf.mk
