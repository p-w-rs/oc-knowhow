# Virtual memory: mapping frames, adding the missing paging structures, zero-filled frames, one mapping per frame
# capability, read-only copies, alignment, a 2 MiB page, Unmap.
# runs: aarch64 aarch64-mcs riscv64 riscv64-mcs x86_64 x86_64-mcs
# timeout: 300
CHECKS := --expect 'failed twice' --expect 'frames retyped from RAM are zeroed' --expect 'a 2 MiB page at' \
  --expect 'mapping: OK'
include ../../common/sel4.mk
