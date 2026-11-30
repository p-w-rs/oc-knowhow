"""Run a seL4 system in QEMU, watch its serial console and stop QEMU when the run has passed or failed.

seL4 systems never exit: QEMU keeps running after the last line is printed (and ignores SIGALRM, so `timeout`-style
tricks that send it do nothing). This script starts QEMU in its own process group, echoes the console, and checks it:
  - every --expect text must appear, in the given order (default: none, so only the failure checks apply);
  - none of the --fail texts may appear (defaults below: kernel assertion, failed boot, a thread faulting with no
    fault handler, Microkit loader/monitor errors, a Rust panic);
then it stops QEMU (SIGTERM to the group, SIGKILL after 3 s). Exit status 0 = passed, 1 = failed or timed out,
2 = bad arguments. The last lines say why, with the time each expected text appeared.

Board presets (the QEMU command lines from the Microkit 2.4.0 manual, chapter 8):
  python qemu_run.py --board qemu_virt_aarch64 --image build/loader.img --expect "hello, world"
  python qemu_run.py --board x86_64_generic --image build/loader.img        (sel4_32.elf next to it is the kernel)
Systems built with seL4_tools' CMake (root tasks, sel4test): the command its generated `simulate` script would run:
  python qemu_run.py --simulate build/aarch64 --expect "All is well in the universe"
(with UseRiscVOpenSBI=OFF the image is the bare ELF loader, so the script's "-bios none" is dropped and QEMU's own
OpenSBI starts it). Any other QEMU command: put it after --, e.g.
  python qemu_run.py --expect "All is well" -- qemu-system-aarch64 -machine virt -cpu cortex-a53 -m 1G \\
      -nographic -kernel images/sel4test-driver-image-arm-qemu-arm-virt
With --board, arguments after -- are appended to the preset (e.g. -- -device virtio-net-device,netdev=n0 …).
QEMU is looked up in --qemu-dir, then $QEMU_DIR, then ../.tools/qemu/bin (next to this script), then PATH.
"""

import argparse
import os
import re
import selectors
import shlex
import shutil
import signal
import subprocess
import sys
import time

DEFAULT_FAIL = [
    "seL4 failed assertion",          # kernel assert (debug kernels)
    "kernel init failed",             # "ERROR: kernel init failed" from the boot code
    "while trying to handle:",        # a thread faulted and has no fault handler (debug printing kernels)
    "LDR|ERROR",                      # Microkit loader
    "MON|ERROR",                      # Microkit monitor: a protection domain faulted
    "panicked at",                    # Rust panic (capDL initialiser, Rust root tasks and protection domains)
]

LOADER_ADDR = "0x70000000"            # loader_link_address of the QEMU virt AArch64 boards (Microkit build_sdk.py)


def preset(board, image, kernel, smp, memory):
    """QEMU program and arguments for a Microkit board, from the Microkit manual."""
    if board in ("qemu_virt_aarch64", "qemu_virt_aarch64_el1"):
        machine = "virt,virtualization=on" if board == "qemu_virt_aarch64" else "virt"
        args = ["-machine", machine, "-cpu", "cortex-a53", "-m", f"size={memory or '2G'}", "-nographic",
                "-serial", "mon:stdio", "-device", f"loader,file={image},addr={LOADER_ADDR},cpu-num=0"]
        program = "qemu-system-aarch64"
    elif board == "qemu_virt_riscv64":
        args = ["-machine", "virt", "-m", f"size={memory or '2G'}", "-nographic", "-serial", "mon:stdio",
                "-kernel", image]
        program = "qemu-system-riscv64"
    elif board in ("x86_64_generic", "x86_64_generic_vtx"):
        # QEMU's multiboot loader only takes 32-bit ELF kernels: sel4_32.elf, with the Microkit image as module.
        kernel = kernel or os.path.join(os.path.dirname(os.path.abspath(image)), "sel4_32.elf")
        cpu = "qemu64,+fsgsbase,+pdpe1gb,+xsaveopt,+xsave" + (",+vmx" if board.endswith("_vtx") else "")
        args = ["-cpu", cpu, "-m", memory or "1G", "-display", "none", "-serial", "mon:stdio",
                "-kernel", kernel, "-initrd", image]
        program = "qemu-system-x86_64"
    else:
        raise SystemExit(f"qemu_run: unknown board {board!r} (known: qemu_virt_aarch64, qemu_virt_aarch64_el1, "
                         "qemu_virt_riscv64, x86_64_generic, x86_64_generic_vtx; or give the command after --)")
    if smp:
        args += ["-smp", str(smp)]
    return program, args


def simulate_command(build, extra_args=()):
    """The QEMU command of a seL4_tools build folder: its simulate script's --dry-run, adjusted as described above."""
    build = os.path.abspath(build)
    script = os.path.join(build, "simulate")
    if not os.path.isfile(script):
        raise SystemExit(f"qemu_run: no simulate script in {build} (GenerateSimulateScript() and SIMULATION=ON)")
    r = subprocess.run([sys.executable, script, "--dry-run", *extra_args], cwd=build, capture_output=True, text=True)
    m = re.search(r"QEMU command: (.*)", r.stderr)
    if not m:
        raise SystemExit(f"qemu_run: {script} --dry-run printed no QEMU command:\n{r.stdout}{r.stderr}")
    args = shlex.split(m.group(1))
    try:
        with open(os.path.join(build, "CMakeCache.txt"), encoding="utf-8") as f:
            cache = f.read()
    except OSError:
        cache = ""
    if re.search(r"^UseRiscVOpenSBI:BOOL=OFF$", cache, re.M) and "-bios" in args:
        at = args.index("-bios")
        if at + 1 < len(args) and args[at + 1] == "none":
            del args[at:at + 2]
    for flag in ("-kernel", "-initrd"):
        if flag in args:
            at = args.index(flag) + 1
            args[at] = os.path.join(build, args[at])
    return args[0], args[1:]


def find_qemu(program, qemu_dir):
    if os.sep in program:
        return program
    here = os.path.dirname(os.path.abspath(__file__))
    for folder in (qemu_dir, os.environ.get("QEMU_DIR"), os.path.join(here, "..", ".tools", "qemu", "bin")):
        if folder and os.path.isfile(os.path.join(folder, program)):
            return os.path.normpath(os.path.join(folder, program))
    found = shutil.which(program)
    if not found:
        raise SystemExit(f"qemu_run: {program} not found (give --qemu-dir or set QEMU_DIR)")
    return found


def unescape(text):
    return text.encode("utf-8").decode("unicode_escape")


def stop(process):
    """SIGTERM to QEMU's process group, SIGKILL after 3 s."""
    if process.poll() is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=3)
    except (ProcessLookupError, PermissionError):
        pass
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()


def main():
    argv = sys.argv[1:]
    extra = []
    if "--" in argv:
        at = argv.index("--")
        argv, extra = argv[:at], argv[at + 1:]
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--board", help="Microkit board preset (else the QEMU command follows --)")
    p.add_argument("--simulate", metavar="BUILD_DIR", help="seL4_tools build folder: run its simulate script's command")
    p.add_argument("--simulate-args", default="", metavar="ARGS",
                   help="options for the simulate script, e.g. '--extra-cpu-opts +tsc-deadline'")
    p.add_argument("--image", help="system image (Microkit: loader.img)")
    p.add_argument("--kernel", help="x86-64: the 32-bit kernel ELF (default: sel4_32.elf next to the image)")
    p.add_argument("--smp", type=int, help="number of CPUs (for smp-* configurations)")
    p.add_argument("--memory", help="override the preset's -m value")
    p.add_argument("--expect", action="append", default=[],
                   help="text that must appear, in order (repeatable; escapes like \\x1b[31m work)")
    p.add_argument("--fail", action="append", default=[], help="text that fails the run (repeatable; escapes work)")
    p.add_argument("--no-default-fail", action="store_true", help="only the --fail texts count as failures")
    p.add_argument("--allow", action="append", default=[], metavar="TEXT",
                   help="drop TEXT from the default failure texts, e.g. 'MON|ERROR' when a fault report is expected")
    p.add_argument("--send-after", nargs=2, action="append", default=[], metavar=("TEXT", "INPUT"),
                   help="once TEXT has appeared, type INPUT into the console (escapes like \\n work)")
    p.add_argument("--then", metavar="COMMAND",
                   help="once every --expect text has appeared, run this shell command while QEMU keeps "
                        "running (e.g. a client talking to the system over a forwarded port); it must exit 0")
    p.add_argument("--timeout", type=float, default=120, help="seconds before giving up (default 120)")
    p.add_argument("--settle", type=float, default=0.5,
                   help="seconds to keep watching after the last expected text (default 0.5)")
    p.add_argument("--qemu-dir", help="folder with the qemu-system-* programs")
    p.add_argument("--log", help="also write the console output to this file")
    p.add_argument("--quiet", action="store_true", help="print only the result (and the last lines on failure)")
    a = p.parse_args(argv)
    a.expect = [unescape(t) for t in a.expect]
    a.fail = [unescape(t) for t in a.fail]

    if a.board:
        if not a.image:
            p.error("--board needs --image")
        program, args = preset(a.board, a.image, a.kernel, a.smp, a.memory)
        args += extra
    elif a.simulate:
        program, args = simulate_command(a.simulate, shlex.split(a.simulate_args))
        args += extra
    elif extra:
        program, args = extra[0], extra[1:]
    else:
        p.error("give --board and --image, or the QEMU command after --")
    if a.then and not a.expect:
        p.error("--then needs at least one --expect text: it starts once they have all appeared")
    command = [find_qemu(program, a.qemu_dir)] + args
    unknown = [t for t in a.allow if t not in DEFAULT_FAIL]
    if unknown:
        p.error(f"--allow {unknown[0]!r} is not a default failure text ({', '.join(map(repr, DEFAULT_FAIL))})")
    fails = a.fail + ([] if a.no_default_fail else [t for t in DEFAULT_FAIL if t not in a.allow])
    longest = max([len(f) for f in fails] + [1])
    sends = [[unescape(text), unescape(data), False] for text, data in a.send_after]

    print("qemu_run: " + " ".join(command), flush=True)
    start = time.monotonic()
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               start_new_session=True)
    for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(signum, lambda n, f: (stop(process), sys.exit(130)))
    selector = selectors.DefaultSelector()
    selector.register(process.stdout, selectors.EVENT_READ, "qemu")
    log = open(a.log, "w", encoding="utf-8") if a.log else None
    console = ""
    position = 0               # where the search for the next expected text starts
    matched = []               # (seconds, text)
    failure = None
    passed_at = None
    all_matched_at = None      # when the last expected text appeared
    then = None                # the --then command, once started
    then_open = False          # its output pipe is still open
    then_line = b""
    then_wrote_last = False    # the last output line came from the --then command
    try:
        while True:
            now = time.monotonic()
            if passed_at is not None and now - passed_at >= a.settle:
                break
            if now - start >= a.timeout:
                failure = f"timed out after {a.timeout:g} s" + (" (--then command still running)" if then else "")
                break
            chunk = None
            for key, _ in selector.select(timeout=0.1):
                data = os.read(key.fileobj.fileno(), 65536)
                if key.data == "qemu":
                    chunk = data
                    continue
                if not data:
                    selector.unregister(key.fileobj)
                    then_open = False
                    data = b"\n" if then_line else b""
                then_line += data
                while b"\n" in then_line:
                    line, then_line = then_line.split(b"\n", 1)
                    # on a line of its own even when QEMU's last output did not end one
                    shown = ("" if console.endswith("\n") or then_wrote_last else "\n") + "then: " \
                        + line.decode("utf-8", errors="replace") + "\n"
                    then_wrote_last = True
                    sys.stdout.write(shown)
                    sys.stdout.flush()
                    if log:
                        log.write(shown)
            if then and not then_open and then.poll() is not None and passed_at is None:
                if then.returncode != 0:
                    failure = f"--then command exited with status {then.returncode}"
                    break
                passed_at = time.monotonic()
            # --then starts once every expected text has appeared and the line holding the last one is complete (or
            # 0.5 s later, for a prompt that never ends its line), checked on every pass, not only when QEMU prints
            if a.then and then is None and all_matched_at is not None and \
                    (console.find("\n", position) >= 0 or time.monotonic() - all_matched_at >= 0.5):
                print(("" if console.endswith("\n") else "\n") + f"qemu_run: running --then command: {a.then}",
                      flush=True)
                then = subprocess.Popen(a.then, shell=True, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, start_new_session=True)
                selector.register(then.stdout, selectors.EVENT_READ, "then")
                then_open = True
            if chunk == b"" or (chunk is None and process.poll() is not None):
                process.wait()
                if passed_at is None:
                    failure = f"QEMU exited with status {process.returncode}"
                break
            if chunk is None:
                continue
            text = chunk.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "")
            then_wrote_last = False
            if not a.quiet:
                sys.stdout.write(text)
                sys.stdout.flush()
            if log:
                log.write(text)
            scan_from = max(0, len(console) - longest)
            console += text
            for item in sends:
                if not item[2] and item[0] in console:
                    item[2] = True
                    process.stdin.write(item[1].encode("utf-8"))
                    process.stdin.flush()
            while len(matched) < len(a.expect):
                at = console.find(a.expect[len(matched)], position)
                if at < 0:
                    break
                matched.append((time.monotonic() - start, a.expect[len(matched)]))
                position = at + len(a.expect[len(matched) - 1])
            bad = next((f for f in fails if console.find(f, scan_from) >= 0), None)
            if bad:
                failure = f"found failure text {bad!r}"
                time.sleep(0.2)   # let the rest of the error report arrive
                try:
                    while any(key.data == "qemu" for key, _ in selector.select(timeout=0.2)):
                        more = os.read(process.stdout.fileno(), 65536)
                        if not more:
                            break
                        more = more.decode("utf-8", errors="replace").replace("\r", "")
                        console += more
                        if not a.quiet:
                            sys.stdout.write(more)
                        if log:
                            log.write(more)
                except OSError:
                    pass
                break
            if passed_at is None and all_matched_at is None and len(matched) == len(a.expect) and a.expect:
                all_matched_at = time.monotonic()
                if not a.then:
                    passed_at = all_matched_at
    finally:
        if then is not None:
            stop(then)
        stop(process)
        if log:
            log.close()
    elapsed = time.monotonic() - start
    if not a.expect and not a.then and failure and failure.startswith("timed out"):
        failure = None          # no expected texts: running until the timeout without a failure text is a pass
    if not console.endswith("\n") and not then_wrote_last:
        print()
    for seconds, text in matched:
        shown = text if text.isprintable() else repr(text)[1:-1]    # control characters (colours) as escapes
        print(f"qemu_run: {seconds:7.2f} s  {shown}")
    if failure or len(matched) < len(a.expect):
        missing = [t for t in a.expect[len(matched):]]
        if a.quiet:
            print("\n".join(console.rstrip("\n").split("\n")[-25:]))
        reason = failure or "QEMU stopped"
        print(f"qemu_run: FAILED ({reason}; matched {len(matched)}/{len(a.expect)} expected texts"
              + (f"; next missing: {missing[0]!r}" if missing else "") + f"; {elapsed:.1f} s)")
        return 1
    print(f"qemu_run: OK ({len(matched)}/{len(a.expect)} expected texts, {elapsed:.1f} s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
