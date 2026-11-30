# Make a raw disk image with a GPT (protective MBR + primary/backup header + 128 entries)
# and N empty partitions aligned to 2048 sectors, no file system. Substitute for sDDF's
# tools/mkvirtdisk when mkfs.fat / mkfs.ext4 are not available (the blk example only
# parses the partition table).
# usage: python mkgptdisk.py <image> <size_bytes> [num_partitions]
import os
import struct
import sys
import uuid
import zlib

SECTOR = 512
NUM_ENTRIES = 128
ENTRY_SIZE = 128
ENTRY_SECTORS = NUM_ENTRIES * ENTRY_SIZE // SECTOR  # 32
LINUX_FS_GUID = uuid.UUID("0FC63DAF-8483-4772-8E79-3D69D8477DE4")


def header(lba_self, lba_alt, first_usable, last_usable, disk_guid, entries_lba, entries_crc):
    fields = struct.pack(
        "<8sIIIIQQQQ16sQIII",
        b"EFI PART", 0x00010000, 92, 0, 0,
        lba_self, lba_alt, first_usable, last_usable,
        disk_guid.bytes_le, entries_lba, NUM_ENTRIES, ENTRY_SIZE, entries_crc,
    )
    crc = zlib.crc32(fields) & 0xFFFFFFFF
    fields = fields[:16] + struct.pack("<I", crc) + fields[20:]
    return fields + bytes(SECTOR - len(fields))


def main():
    path, size = sys.argv[1], int(sys.argv[2])
    nparts = int(sys.argv[3]) if len(sys.argv) > 3 else 1
    total = size // SECTOR
    first_usable = 2 + ENTRY_SECTORS
    last_usable = total - 1 - ENTRY_SECTORS - 1
    start = 2048
    per = ((last_usable + 1 - start) // nparts) // 2048 * 2048
    entries = bytearray(NUM_ENTRIES * ENTRY_SIZE)
    for i in range(nparts):
        s = start + i * per
        e = s + per - 1
        struct.pack_into("<16s16sQQQ72s", entries, i * ENTRY_SIZE,
                         LINUX_FS_GUID.bytes_le, uuid.uuid4().bytes_le, s, e, 0,
                         f"part{i}".encode("utf-16-le"))
    ecrc = zlib.crc32(entries) & 0xFFFFFFFF
    disk_guid = uuid.uuid4()
    mbr = bytearray(SECTOR)
    struct.pack_into("<B3sB3sII", mbr, 446, 0, b"\x00\x02\x00", 0xEE, b"\xff\xff\xff", 1,
                     min(total - 1, 0xFFFFFFFF))
    mbr[510:512] = b"\x55\xaa"
    with open(path, "wb") as f:
        f.truncate(size)
        f.seek(0)
        f.write(mbr)
        f.write(header(1, total - 1, first_usable, last_usable, disk_guid, 2, ecrc))
        f.write(entries)
        f.seek((total - 1 - ENTRY_SECTORS) * SECTOR)
        f.write(entries)
        f.write(header(total - 1, 1, first_usable, last_usable, disk_guid, total - 1 - ENTRY_SECTORS, ecrc))
    print(f"{path}: {size} bytes, {nparts} GPT partition(s) of {per} sectors starting at LBA {start}")


if __name__ == "__main__":
    main()
