# sDDF's echo server: a virtIO network driver, receive and transmit virtualisers, a copier per client and two lwIP
# clients that each get an address by DHCP and echo UDP (port 1235) and TCP (port 1236). QEMU's user-mode network
# (slirp) is the DHCP server; 10.0.2.15 and 10.0.2.16 are the addresses it hands out first. As in sDDF's CI
# (ci/examples/echo_server.py) both DHCP requests must finish; then tools/net_echo.py sends traffic from this computer
# through forwarded ports (on 127.0.0.1 only, free ports picked at build time) to both clients and checks the echoes.
# runs: qemu_virt_aarch64 qemu_virt_riscv64 x86_64_generic
# environment: sddf
# timeout: 300
SDDF_EXAMPLE := echo_server
TIMEOUT := 180
FORWARD = hostfwd=udp:127.0.0.1:$(word 1,$(PORTS))-10.0.2.15:1235,$\
  hostfwd=udp:127.0.0.1:$(word 2,$(PORTS))-10.0.2.16:1235,$\
  hostfwd=tcp:127.0.0.1:$(word 3,$(PORTS))-10.0.2.15:1236,$\
  hostfwd=tcp:127.0.0.1:$(word 4,$(PORTS))-10.0.2.16:1236
QEMU_EXTRA = $(QEMU_NET_ARGS) -netdev user,id=netdev0,$(FORWARD)
CHECKS = --expect 'DHCP request finished' --expect 'DHCP request finished' \
  --then 'python $(SEL4_EXAMPLES)/tools/net_echo.py --name echo $(foreach i,1 2,--udp 127.0.0.1:$(word $(i),$(PORTS))) \
  $(foreach i,3 4,--tcp 127.0.0.1:$(word $(i),$(PORTS)))'
# x86-64: the network driver PD has a sporadic budget (100 us every 400 us) that the MCS kernel refills only on timer
# interrupts, and QEMU gives x86-64 MCS kernels none on computers that are not x86-64 (see sel4/07_mcs): the driver
# then runs only when another interrupt arrives: DHCP took 9-113 s there, varying from run to run (0.1-8 s elsewhere).
# riscv64 on an aarch64 Linux computer (a Jetson AGX Orin): QEMU's riscv64 guest loses this system's network traffic;
# the network driver stalls for tens of seconds, so DHCP or the echoes fail. The same system passes there as an
# aarch64 guest, and as a riscv64 guest on macOS and on x86-64 Linux; -rtc clock=vm and -accel tcg,thread=single
# change nothing, -icount shift=auto helps only partly. Cause not found.
HOST := $(shell uname -s)-$(shell uname -m)
ifeq ($(CONFIG),x86_64_generic)
  ifneq ($(shell uname -m),x86_64)
    UNSUPPORTED := QEMU gives x86-64 MCS kernels no timer interrupts on this $(shell uname -m) computer, which starves \
      the network driver
  endif
endif
ifeq ($(CONFIG)/$(HOST),qemu_virt_riscv64/Linux-aarch64)
  UNSUPPORTED := QEMU loses this riscv64 system's network traffic on aarch64 Linux computers (see the Makefile)
endif
include ../../common/sddf.mk
PORTS := $(shell python $(SEL4_EXAMPLES)/tools/net_echo.py --pick-ports udp udp tcp tcp)
