# sDDF's block example: a virtIO block driver, a block virtualiser that gives each client one partition of the disk
# (it reads the MBR or GPT partition table), and a client that writes a text through the queues and reads it back.
# The disk: 16 MiB with a GPT and one partition at LBA 2048, made by tools/mkgptdisk.py (sDDF's tools/mkvirtdisk would
# also format it, with fdisk and mkfs.fat, which conda-forge does not have; the example needs no file system).
# Checks as in sDDF's CI (ci/examples/blk.py), plus: the client sees only the partition (14 MiB, 0xe00000 bytes); a
# mismatch in the read-back data fails the run (the client logs it and still says "successfully finished"); and after
# QEMU stops, the text is in the disk image where the partition starts: its block 0 is the disk's byte 1 MiB.
# runs: qemu_virt_aarch64 qemu_virt_riscv64 x86_64_generic
# environment: sddf
# timeout: 300
SDDF_EXAMPLE := blk
PREPARE = disk
QEMU_EXTRA = -drive file=$(abspath $(BUILD))/disk.img,if=none,format=raw,id=hd $(QEMU_BLK_ARGS)
CHECKS := --fail 'CLIENT|ERROR' --expect 'CLIENT|INFO: starting' --expect 'device config ready' \
  --expect 'device size: 0xe00000 bytes' --expect 'basic: STATE_CHECK_READ state' \
  --expect 'CLIENT|INFO: basic: successfully finished!'
AFTER_RUN = python $(SEL4_EXAMPLES)/tools/check_disk.py $(BUILD)/disk.img --offset $$((2048 * 512)) \
  --file $(SDDF)/examples/blk/basic_data.txt --name blk
include ../../common/sddf.mk

# A fresh disk for every run: the client writes to it
.PHONY: disk
disk:
	mkdir -p $(BUILD)
	python $(SEL4_EXAMPLES)/tools/mkgptdisk.py $(BUILD)/disk.img 16777216 1
