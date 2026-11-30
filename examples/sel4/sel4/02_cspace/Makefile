# Capabilities and CSpaces: Copy/Mint/Move/Mutate/Delete/Revoke, their errors, rights, a second CNode with a guard,
# untyped memory accounting and device untyped.
# runs: aarch64 aarch64-mcs riscv64 riscv64-mcs x86_64 x86_64-mcs
# timeout: 300
CHECKS := --expect 'cspace: Move emptied the source' --expect 'Revoke on the endpoint deleted' --expect 'cspace: OK'
include ../../common/sel4.mk
