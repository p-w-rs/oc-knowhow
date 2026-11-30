"""Talk to echo servers inside a QEMU guest through user-mode networking's forwarded ports, and check the replies.

  python net_echo.py --pick-ports udp udp tcp tcp
prints free port numbers on 127.0.0.1 (one per word), for QEMU's hostfwd=udp:127.0.0.1:<port>-<guest>:<port>.
  python net_echo.py --udp 127.0.0.1:40001 --tcp 127.0.0.1:40003 [--count 20] [--name echo]
sends --count datagrams of random sizes and contents to each UDP address and expects each one back unchanged (sending
a datagram again after 1 s without its echo, up to 4 times; a datagram never echoed is lost: the test goes on, to show
whether later ones get through, and stops after 3 lost in a row), and pushes 64 KiB through each TCP address and
expects the same bytes back within --tcp-limit seconds. Every check has a deadline, so a stalled guest gives a
report (what got through, and when it stopped) instead of a hang. Prints one line per check and "<name>: OK", or
"<name>: FAILED: …"; exit status 0 or 1.
"""

import argparse
import os
import selectors
import socket
import statistics
import sys
import time


def pick_ports(kinds):
    held = []
    for kind in kinds:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM if kind == "udp" else socket.SOCK_STREAM)
        s.bind(("127.0.0.1", 0))
        held.append(s)  # kept open until all are chosen, so the ports differ
    print(" ".join(str(s.getsockname()[1]) for s in held))
    for s in held:
        s.close()


def address(text):
    host, port = text.rsplit(":", 1)
    return host, int(port)


def udp_check(target, count, name, wait=1.0, tries=4):
    where = f"udp {target[0]}:{target[1]}"
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    times, lost, resent, stale = [], [], 0, 0
    start = time.monotonic()
    in_a_row = 0
    try:
        for i in range(count):
            payload = os.urandom(64 + (i * 97) % 1337)
            echoed = False
            for attempt in range(tries):
                resent += attempt > 0
                t0 = time.monotonic()
                sock.sendto(payload, target)
                end = t0 + wait
                while not echoed:
                    left = end - time.monotonic()
                    if left <= 0:
                        break
                    sock.settimeout(left)
                    try:
                        data, _ = sock.recvfrom(65536)
                    except socket.timeout:
                        break
                    if data == payload:
                        echoed = True
                        times.append(time.monotonic() - t0)
                    else:
                        stale += 1  # the late echo of an earlier datagram
                if echoed:
                    break
            if echoed:
                in_a_row = 0
                continue
            lost.append(f"#{i + 1} ({len(payload)} bytes, at {time.monotonic() - start:.1f} s)")
            in_a_row += 1
            if in_a_row == 3:
                lost.append("then stopped: 3 lost in a row")
                break
    finally:
        sock.close()
    median = f"median round trip {statistics.median(times) * 1000:.1f} ms" if times else "no echo at all"
    summary = f"{len(times)} of {count} datagrams of 64-1400 bytes echoed unchanged, {median}, {resent} resent" \
        + (f", {stale} late echoes" if stale else "")
    if lost:
        print(f"{name}: FAILED: {where}: {summary}; never echoed: {', '.join(lost)}")
        return False
    print(f"{name}: {where}: {summary}")
    return True


def tcp_check(target, name, limit, size=65536):
    where = f"tcp {target[0]}:{target[1]}"
    deadline = time.monotonic() + 10
    while True:
        try:
            sock = socket.create_connection(target, timeout=5)
            break
        except OSError as error:
            if time.monotonic() > deadline:
                print(f"{name}: FAILED: cannot connect to {where}: {error}")
                return False
            time.sleep(0.5)
    payload = os.urandom(size)
    sent, received = 0, bytearray()
    t0 = last = time.monotonic()
    sock.setblocking(False)
    selector = selectors.DefaultSelector()
    selector.register(sock, selectors.EVENT_READ | selectors.EVENT_WRITE)
    why = None
    try:
        while len(received) < size and why is None:
            left = t0 + limit - time.monotonic()
            if left <= 0:
                why = f"{len(received)} of {size} bytes echoed after {limit:g} s ({sent} sent; nothing for the last " \
                      f"{time.monotonic() - last:.1f} s)"
                break
            for _, mask in selector.select(timeout=min(left, 0.5)):
                if mask & selectors.EVENT_WRITE and sent < size:
                    sent += sock.send(payload[sent:sent + 16384])
                    last = time.monotonic()
                    if sent == size:
                        selector.modify(sock, selectors.EVENT_READ)
                if mask & selectors.EVENT_READ:
                    chunk = sock.recv(65536)
                    if not chunk:
                        why = f"connection closed after {len(received)} of {size} bytes echoed ({sent} sent)"
                        break
                    received += chunk
                    last = time.monotonic()
    except OSError as error:
        why = f"{error} after {len(received)} of {size} bytes echoed ({sent} sent)"
    finally:
        selector.close()
        sock.close()
    if why is None and bytes(received) != payload:
        why = f"the {len(received)} bytes that came back differ from the {size} sent"
    if why:
        print(f"{name}: FAILED: {where}: {why}")
        return False
    print(f"{name}: {where}: {size} bytes echoed unchanged in {(time.monotonic() - t0) * 1000:.0f} ms")
    return True


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--pick-ports", nargs="+", choices=["udp", "tcp"], metavar="udp|tcp")
    p.add_argument("--udp", action="append", default=[], type=address, metavar="HOST:PORT")
    p.add_argument("--tcp", action="append", default=[], type=address, metavar="HOST:PORT")
    p.add_argument("--count", type=int, default=20, help="datagrams per UDP address (default 20)")
    p.add_argument("--tcp-limit", type=float, default=20, help="seconds for each TCP echo (default 20)")
    p.add_argument("--name", default="echo")
    a = p.parse_args()
    if a.pick_ports:
        pick_ports(a.pick_ports)
        return 0
    if not a.udp and not a.tcp:
        p.error("give --udp and/or --tcp addresses, or --pick-ports")
    results = [udp_check(t, a.count, a.name) for t in a.udp] + [tcp_check(t, a.name, a.tcp_limit) for t in a.tcp]
    print(f"{a.name}: OK" if all(results) else f"{a.name}: FAILED")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
