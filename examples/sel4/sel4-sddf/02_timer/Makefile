# sDDF's timer example: a passive timer driver PD that clients call (PPC) to read the time and set timeouts; a
# timeout arrives as a notification. The client sets a 1-second timeout again each time one fires. As sDDF's CI
# (ci/examples/timer.py) checks, consecutive timeouts must be 1 s apart within 5 %.
# runs: qemu_virt_aarch64 qemu_virt_riscv64 x86_64_generic
# environment: sddf
# timeout: 300
SDDF_EXAMPLE := timer
CHECKS := --expect 'CLIENT|INFO: starting' --expect 'The time was is: ' --expect 'Set a time out for 1 second' \
  $(foreach i,1 2 3 4 5 6,--expect 'Got a timeout!' --expect 'The time (in nanoseconds) was: ')
AFTER_RUN = python $(SEL4_EXAMPLES)/tools/check_intervals.py $(BUILD)/console.log --name timer --count 6 \
  --pattern 'The time \(in nanoseconds\) was: (\d+)' --interval 1e9 --tolerance 0.05
include ../../common/sddf.mk
