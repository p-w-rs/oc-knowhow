# sel4test, seL4's own test suite (driver + tests apps, seL4_libs, util_libs), from the 17.0.0 release manifest.
# runs: aarch64 aarch64-mcs riscv64 x86_64
# timeout: 900
SEL4_TREE ?= $(abspath ../../.tools/sel4-tree)
PROJECT := $(SEL4_TREE)/projects/sel4test
SETTINGS := $(PROJECT)/settings.cmake
TIMEOUT := 600
CHECKS := --expect 'Starting test suite sel4test' --expect 'Test suite passed.' --expect 'All is well in the universe' --fail FAILED
include ../../common/sel4.mk
