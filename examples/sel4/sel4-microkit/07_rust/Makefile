# A protection domain in Rust (rust-sel4 v6.0.0, sel4-microkit crate) serving a C one: PPCs, shared memory and
# notifications across languages. Built with stable Rust from conda-forge: RUSTC_BOOTSTRAP=1 unlocks the unstable
# features rust-sel4 uses and cargo's -Z build-std, which compiles core and alloc for the seL4 target from rust-src.
# The first build fetches rust-sel4 and its crates (Cargo.lock pins them) into .tools/cargo.
# runs: qemu_virt_aarch64 qemu_virt_riscv64 x86_64_generic
# environment: rust
# timeout: 1200
SYSTEM := rust.system
PDS := client
client_SRCS := client.c
EXTRA_ELFS = $(BUILD)/server.elf
CHECKS := --expect 'server (Rust): init' --expect 'client (C): the Rust server added' \
  --expect 'notified back by the Rust server' --expect 'rust: OK'
include ../../common/microkit.mk

# rust-sel4's target specifications (support/targets in its repository) for user-level seL4 programs; -minimal: no
# thread-local storage, which a protection domain does not set up
RUST_TARGET_aarch64 := aarch64-sel4-minimal
RUST_TARGET_riscv64 := riscv64gc-sel4-minimal
RUST_TARGET_x86_64 := x86_64-sel4-minimal
RUST_TARGET := $(RUST_TARGET_$(ARCH))
CARGO_HOME ?= $(SEL4_EXAMPLES)/.tools/cargo

# SEL4_INCLUDE_DIRS: the libsel4 headers rust-sel4's build script turns into Rust (with bindgen, hence libclang).
# The target is given by name and found in RUST_TARGET_PATH, as rust-sel4 does: cargo 1.100 refuses a path to a
# .json file unless -Zjson-target-spec is given. -Zunstable-options must reach rustc too: it guards custom targets.
$(BUILD)/server.elf: server/Cargo.toml server/Cargo.lock $(wildcard server/src/*.rs) | $(BUILD)
	cd server && CARGO_HOME=$(CARGO_HOME) RUSTC_BOOTSTRAP=1 RUSTFLAGS=-Zunstable-options \
	  RUST_TARGET_PATH=$(abspath support/targets) LIBCLANG_PATH=$(CONDA_PREFIX)/lib \
	  SEL4_INCLUDE_DIRS=$(BOARD_DIR)/include \
	  cargo build --locked --release -Z build-std=core,alloc,compiler_builtins \
	  -Z build-std-features=compiler-builtins-mem --target $(RUST_TARGET) --target-dir $(abspath $(BUILD))/target
	cp $(BUILD)/target/$(RUST_TARGET)/release/server.elf $@
