# The Microkit tool's checks: it rejects a system description with a mistake before anything runs, naming the element
# (with file:line:column) or the cause. Each file in cases/ makes one mistake and says which message to expect;
# tools/sdf_check.py runs the tool on each of them. Nothing boots.
# runs: qemu_virt_aarch64 qemu_virt_riscv64 x86_64_generic
# timeout: 300
PDS := pd
pd_SRCS := pd.c
SDF_CASES := $(sort $(wildcard cases/*.system))
include ../../common/microkit.mk
