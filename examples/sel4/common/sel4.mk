# Included by the examples that build with seL4's CMake tooling (root tasks, sel4test). Inside the examples' Pixi
# environment:
#   pixi run make -C <example> [run] CONFIG=<aarch64|riscv64|x86_64|aarch64-mcs|riscv64-mcs|x86_64-mcs>
# `make` builds into build/<config>; `make run` boots the image in QEMU and checks the console (tools/qemu_run.py).
# The example's Makefile sets CHECKS (qemu_run.py options such as --expect '<text>') and may set PROJECT and SETTINGS
# (another CMake project and its cache preload) and TIMEOUT (seconds for the QEMU run). Besides qemu_run.py's own
# failure texts (kernel assertions, faults without a handler, …) a line containing "FAILED:" fails the run: the
# examples print "<name>: FAILED: <why>" when a check does not hold.
# When a configuration cannot work on this computer the example sets UNSUPPORTED to the reason: `make run` then
# prints "not run here: <reason>" and stops (FORCE=1 runs it anyway); the examples runner counts that as skipped.
SEL4_EXAMPLES := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/..)
CONFIG ?= aarch64
BUILD ?= build/$(CONFIG)
PROJECT ?= .
SETTINGS ?= $(SEL4_EXAMPLES)/common/settings.cmake
TIMEOUT ?= 120
FAIL ?= --fail 'FAILED:'

.PHONY: all run clean
all:
	bash $(SEL4_EXAMPLES)/tools/sel4-cmake.sh $(CONFIG) $(PROJECT) $(BUILD) -C $(SETTINGS) $(CMAKE_ARGS)

ifneq ($(and $(UNSUPPORTED),$(if $(FORCE),,yes)),)
run:
	@echo 'not run here: $(subst ','\'',$(UNSUPPORTED)) (FORCE=1 runs it anyway)'; exit 2
else
run: all
	python $(SEL4_EXAMPLES)/tools/qemu_run.py --simulate $(BUILD) $(CHECKS) $(FAIL) --timeout $(TIMEOUT) \
	  --log $(BUILD)/console.log
endif

clean:
	rm -rf build
