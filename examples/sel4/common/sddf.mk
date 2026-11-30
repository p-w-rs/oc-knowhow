# Included by the sDDF examples: builds one of sDDF 0.7.0's own examples with sDDF's Makefiles and boots it in QEMU
# with the arguments sDDF's board snippets give (tools/make/board/<board>.mk). Inside the sddf Pixi environment:
#   pixi run -e sddf make -C <example> [run] CONFIG=<qemu_virt_aarch64|qemu_virt_riscv64|x86_64_generic>
# The example's Makefile sets SDDF_EXAMPLE (a folder in sddf/examples), CHECKS (tools/qemu_run.py options) and may set
# QEMU_EXTRA (devices and back ends, e.g. a disk or a network), PREPARE (targets to make before QEMU starts) and
# AFTER_RUN (a command that checks the console log, $(BUILD)/console.log, once QEMU has passed).
# sDDF's own Makefile runs in a build folder of its own (build/<board>-<config>), so the sDDF sources stay untouched.
# When a board cannot work on this computer the example sets UNSUPPORTED to the reason: `make run` then prints
# "not run here: <reason>" and stops (FORCE=1 runs it anyway); the examples runner counts that as skipped.
SEL4_EXAMPLES := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/..)
CONFIG ?= qemu_virt_aarch64
MICROKIT_CONFIG ?= debug
MICROKIT_SDK ?= $(SEL4_EXAMPLES)/.tools/microkit-sdk-2.4.0
SDDF ?= $(SEL4_EXAMPLES)/.tools/sel4-tree/projects/sddf
BUILD ?= build/$(CONFIG)-$(MICROKIT_CONFIG)
TIMEOUT ?= 60
# An sDDF assertion prints "Failed assertion '<expr>' at <file>:<line> …" and traps (the monitor then reports the
# fault, which qemu_run.py also fails on). "<COMPONENT>|ERROR:" lines are not all failures: on QEMU's x86-64 CPU the
# timer driver logs one because it falls back from the TSC to the HPET, so examples add the error texts they care about.
FAIL ?= --fail 'Failed assertion'

ifeq ($(wildcard $(SDDF)/examples/$(SDDF_EXAMPLE)/Makefile),)
  $(error no sDDF example '$(SDDF_EXAMPLE)' in $(SDDF) (pixi run setup fetches the sources))
endif
ifeq ($(wildcard $(SDDF)/tools/make/board/$(CONFIG).mk),)
  $(error sDDF has no board snippet for '$(CONFIG)')
endif

# The board snippet gives QEMU, QEMU_ARCH_ARGS (machine, memory, console, how the image is loaded), QEMU_NET_ARGS and
# QEMU_BLK_ARGS. It names the image $(IMAGE_FILE) and on x86-64 reads the kernel from the SDK.
IMAGE_FILE := $(abspath $(BUILD))/loader.img
MICROKIT_BOARD := $(CONFIG)
include $(SDDF)/tools/make/board/$(CONFIG).mk

.PHONY: all run clean
all:
	mkdir -p $(BUILD)
	$(MAKE) -s -C $(SDDF)/examples/$(SDDF_EXAMPLE) BUILD_DIR=$(abspath $(BUILD)) MICROKIT_SDK=$(MICROKIT_SDK) \
	  MICROKIT_BOARD=$(CONFIG) MICROKIT_CONFIG=$(MICROKIT_CONFIG) TOOLCHAIN=clang PYTHON=python

ifneq ($(and $(UNSUPPORTED),$(if $(FORCE),,yes)),)
run:
	@echo 'not run here: $(subst ','\'',$(UNSUPPORTED)) (FORCE=1 runs it anyway)'; exit 2
else
run: all $(PREPARE)
	python $(SEL4_EXAMPLES)/tools/qemu_run.py $(CHECKS) $(FAIL) --timeout $(TIMEOUT) --log $(BUILD)/console.log \
	  -- $(QEMU) -nographic $(QEMU_ARCH_ARGS) $(QEMU_EXTRA)
	$(AFTER_RUN)
endif

clean:
	rm -rf build
