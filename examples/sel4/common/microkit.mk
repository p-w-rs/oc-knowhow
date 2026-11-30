# Included by the Microkit examples. Inside the examples' Pixi environment:
#   pixi run make -C <example> [run] CONFIG=<qemu_virt_aarch64|qemu_virt_riscv64|x86_64_generic>
# CONFIG is the Microkit board; MICROKIT_CONFIG the SDK configuration (debug by default). `make` compiles every
# protection domain with clang, links it against libmicrokit and runs the Microkit tool (build/<board>/loader.img);
# `make run` boots it in QEMU and checks the console (tools/qemu_run.py).
# The example's Makefile sets SYSTEM (the .system file), PDS (one ELF per name, built from <name>_SRCS) and CHECKS;
# EXTRA_ELFS names protection domains it builds with rules of its own (e.g. Rust), needed before the tool runs.
# When a board cannot work on this computer the example sets UNSUPPORTED to the reason: `make run` then prints
# "not run here: <reason>" and stops (FORCE=1 runs it anyway); the examples runner counts that as skipped.
SEL4_EXAMPLES := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/..)
CONFIG ?= qemu_virt_aarch64
MICROKIT_CONFIG ?= debug
MICROKIT_SDK ?= $(SEL4_EXAMPLES)/.tools/microkit-sdk-2.4.0
BUILD ?= build/$(CONFIG)-$(MICROKIT_CONFIG)
TIMEOUT ?= 60
BOARD_DIR := $(MICROKIT_SDK)/board/$(CONFIG)/$(MICROKIT_CONFIG)
ARCH := $(shell grep 'CONFIG_SEL4_ARCH  ' $(BOARD_DIR)/include/kernel/gen_config.h 2>/dev/null | cut -d' ' -f4)

# The flags of the SDK's own example Makefiles (LLVM=True)
ifeq ($(ARCH),aarch64)
  TARGET := aarch64-none-elf
  ARCH_FLAGS := -mstrict-align
else ifeq ($(ARCH),riscv64)
  TARGET := riscv64-unknown-elf
  ARCH_FLAGS := -march=rv64imafdc_zicsr_zifencei -mabi=lp64d
else ifeq ($(ARCH),x86_64)
  TARGET := x86_64-linux-gnu
  ARCH_FLAGS := -march=x86-64 -mtune=generic
else
  $(error no Microkit SDK board $(CONFIG)/$(MICROKIT_CONFIG) in $(MICROKIT_SDK) (pixi run sdk))
endif
CC := clang -target $(TARGET)
LD := ld.lld
CFLAGS += -nostdlib -ffreestanding -g -O2 -Wall -Wno-unused-function -Werror -I$(BOARD_DIR)/include \
  -I$(SEL4_EXAMPLES)/common $(ARCH_FLAGS)
# A line containing "FAILED:" fails the run: the examples' MK_CHECK (common/mk_ex.h) prints "<pd>: FAILED: <why>"
FAIL ?= --fail 'FAILED:'
LDFLAGS += -L$(BOARD_DIR)/lib
LIBS += -lmicrokit -Tmicrokit.ld

IMAGE := $(BUILD)/loader.img
PD_ELFS := $(addprefix $(BUILD)/,$(addsuffix .elf,$(PDS))) $(EXTRA_ELFS)
.PHONY: all run clean
# SDF_CASES (tool-only examples): `make` builds the protection domains, `make run` runs the Microkit tool on each of
# these system descriptions and checks its exit status and messages (tools/sdf_check.py); nothing boots.
ifdef SDF_CASES
all: $(PD_ELFS)
else
all: $(IMAGE)
endif

$(BUILD)/%.o: %.c $(MAKEFILE_LIST) $(wildcard *.h) $(SEL4_EXAMPLES)/common/mk_ex.h | $(BUILD)
	$(CC) -c $(CFLAGS) $< -o $@

$(BUILD):
	mkdir -p $@

# One ELF per protection domain: <name>.elf from the objects of <name>_SRCS
define pd_rule
$(BUILD)/$(1).elf: $$(addprefix $(BUILD)/,$$($(1)_SRCS:.c=.o))
	$$(LD) $$(LDFLAGS) $$^ $$(LIBS) -o $$@
endef
$(foreach pd,$(PDS),$(eval $(call pd_rule,$(pd))))

$(IMAGE): $(PD_ELFS) $(SYSTEM)
	$(MICROKIT_SDK)/bin/microkit $(SYSTEM) --search-path $(BUILD) --board $(CONFIG) --config $(MICROKIT_CONFIG) \
	  -o $(IMAGE) -r $(BUILD)/report.txt

ifneq ($(and $(UNSUPPORTED),$(if $(FORCE),,yes)),)
run:
	@echo 'not run here: $(subst ','\'',$(UNSUPPORTED)) (FORCE=1 runs it anyway)'; exit 2
else ifdef SDF_CASES
run: all
	python $(SEL4_EXAMPLES)/tools/sdf_check.py --microkit $(MICROKIT_SDK)/bin/microkit --board $(CONFIG) \
	  --config $(MICROKIT_CONFIG) --search-path $(BUILD) --out $(BUILD)/cases $(SDF_CASES)
else
run: all
	python $(SEL4_EXAMPLES)/tools/qemu_run.py --board $(CONFIG) --image $(IMAGE) $(CHECKS) $(FAIL) \
	  --timeout $(TIMEOUT) --log $(BUILD)/console.log $(if $(QEMU_ARGS),-- $(QEMU_ARGS))
endif

clean:
	rm -rf build
