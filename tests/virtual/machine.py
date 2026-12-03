# SPDX-License-Identifier: Apache-2.0
"""One QEMU virt machine running a prepared guest, and the host's ends of its links.

The machine has the board's CPU complex (four Cortex-A53, 1 GiB) under TCG.
Its root is a snapshot drive: the guest writes freely and the disk file never
changes. The PL011 console and both NICs end in Unix sockets in a private
temporary directory, so no frame reaches a host network and nothing needs
privilege. Each NIC carries whole Ethernet frames, one per datagram.
Requirements VT-1 (one command boots the image) and VT-4 (no privilege, no
host network, no build identity in a report): docs/virtual-testing.md.
"""

from __future__ import annotations

import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from image import ETH_MAC, USB_MAC, Guest

QEMU = os.environ.get("QEMU_SYSTEM_AARCH64", "qemu-system-aarch64")
# The board's CPU isolation policy is kept (an RT kernel under TCG starved RCU
# without it); net.ifnames=0 keeps udev from renaming the NICs the guest names.
# hugepages=16 keeps the board's 32 MiB of 2 MiB pages, where the media daemon
# puts its buffers, so the guest's memory is laid out as on the board.
# panic=-1 reboots a panicking kernel at once, and QEMU's -no-reboot turns that
# reboot into QEMU's exit: a panic ends the run instead of waiting out the boot.
DEFAULT_APPEND = ("console=ttyAMA0 root=/dev/vda rootfstype=ext4 rw rootwait panic=-1 "
                  "net.ifnames=0 isolcpus=domain,managed_irq,1-3 nohz_full=1-3 "
                  "rcu_nocbs=1-3 irqaffinity=0 rcu_nocb_poll hugepages=16")
READY = re.compile(rb"VIRTUAL-TEST-READY (\S+)\r?\n")  # the whole line: the release may arrive in parts
# The kernel banner's "(user@host)" names who built the kernel, and on which machine.
# No check reads it, and a report may become a public CI artifact, so the console log,
# the report and error messages carry it redacted. The stream the checks match
# against is unchanged.
BUILD_IDENTITY = re.compile(rb"(Linux version \S+ )\([^()\r\n]*@[^()\r\n]*\)")
# A banner whose "(" is not closed before the line or the data ends: the stream
# stopped (a timeout, QEMU's exit) inside the identity, so all of it is withheld.
UNFINISHED_IDENTITY = re.compile(rb"(Linux version \S+ )\([^()\r\n]*(?=[\r\n]|\Z)")
WITHHELD = b"(<build user>@<build host>)"
ERROR_TAIL = 3000  # characters of console output an error message quotes
CONSOLE_WAIT = 10.0  # seconds QEMU has, once started, to open its console socket


def qemu_end(status: int | None) -> str:
    """How QEMU ended, from Popen's status: None while it still runs, negative for a signal.

    None comes only from Machine.start(), which stops QEMU right after asking: hence "was stopped".
    """
    if status is None:
        return "QEMU was still running, and was stopped"
    if status < 0:
        return f"QEMU was killed by signal {-status}"
    return f"QEMU exited with status {status}"


def redact(data: bytes) -> bytes:
    """data with the kernel banner's build user and host replaced by placeholders.

    A banner cut before its closing parenthesis loses everything after "(".
    """
    data = BUILD_IDENTITY.sub(rb"\1" + WITHHELD, data)
    return UNFINISHED_IDENTITY.sub(rb"\1" + WITHHELD[:-1], data)


class MachineError(Exception):
    """QEMU or the guest did not do what the smoke set needs; the message says what."""


class FramePort:
    """The host's end of one guest NIC: whole Ethernet frames over a Unix datagram socket."""

    def __init__(self, directory: Path, name: str):
        self.name = name
        self.host_path = directory / f"{name}.host"
        self.qemu_path = directory / f"{name}.qemu"
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.sock.bind(str(self.host_path))

    def netdev(self, ident: str) -> str:
        """QEMU's -netdev value: a dgram link from QEMU's socket to the host's."""
        return (f"dgram,id={ident},local.type=unix,local.path={self.qemu_path},"
                f"remote.type=unix,remote.path={self.host_path}")

    def send(self, frame: bytes) -> None:
        """One whole frame to the guest NIC."""
        self.sock.sendto(frame, str(self.qemu_path))

    def drain(self) -> None:
        """Discard every frame already queued, so a check sees only what follows."""
        self.sock.setblocking(False)
        try:
            while True:
                self.sock.recv(65536)
        except BlockingIOError:
            pass
        finally:
            self.sock.setblocking(True)

    def wait_for(self, seconds: float, match) -> bytes | None:
        """The first frame for which match(frame) is true within the time, else None."""
        deadline = time.monotonic() + seconds
        while (left := deadline - time.monotonic()) > 0:
            self.sock.settimeout(left)
            try:
                frame = self.sock.recv(65536)
            except TimeoutError:
                return None
            if match(frame):
                return frame
        return None

    def close(self) -> None:
        """Close the host's socket."""
        self.sock.close()


class Console:
    """The guest's root shell on its PL011, reached through QEMU's console socket.

    A reader thread keeps the whole console stream, so a check can look back at
    boot output and the stream never blocks the guest. Each complete line also
    goes to the log file, redacted, so a banner split across reads is still caught;
    an unfinished last line is redacted as cut when the stream ends.
    """

    def __init__(self, path: Path, log: Path, alive=lambda: True):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        deadline = time.monotonic() + CONSOLE_WAIT  # QEMU creates the socket just after it starts
        while True:
            try:
                self.sock.connect(str(path))
                break
            except (FileNotFoundError, ConnectionRefusedError):
                if not alive():
                    self.sock.close()
                    raise MachineError("QEMU exited before it opened its console socket")
                if time.monotonic() > deadline:
                    self.sock.close()
                    raise MachineError(f"QEMU did not open its console socket within {CONSOLE_WAIT:g} s")
                time.sleep(0.1)
        self.buffer = bytearray()
        self.changed = threading.Condition()
        self.log = log.open("ab")
        self.closed = False
        self.serial = 0
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self) -> None:
        """The reader thread: buffer every block, log each complete line redacted, until EOF."""
        partial = b""
        try:
            while block := self.sock.recv(65536):
                *lines, partial = (partial + block).split(b"\n")
                for line in lines:
                    self.log.write(redact(line) + b"\n")
                self.log.flush()
                with self.changed:
                    self.buffer += block
                    self.changed.notify_all()
        except OSError:
            pass  # close() shut the socket down while QEMU still held it open
        finally:
            self.log.write(redact(partial))
            self.log.flush()
            with self.changed:
                self.closed = True
                self.changed.notify_all()

    def wait_for(self, pattern: re.Pattern, start: int, seconds: float, alive=lambda: True):
        """The first match of pattern in the stream after offset start; MachineError on timeout."""
        deadline = time.monotonic() + seconds
        with self.changed:
            while not (found := pattern.search(self.buffer, start)):
                left = deadline - time.monotonic()
                if left <= 0 or self.closed or not alive():
                    raise MachineError(self._why(seconds, left <= 0))
                self.changed.wait(min(left, 1.0))
            return found

    def _why(self, seconds: float, timed_out: bool) -> str:
        """A wait's error message: why it ended, and the redacted end of the console."""
        tail = redact(bytes(self.buffer))[-ERROR_TAIL:].decode(errors="replace")  # redact, then cut
        reason = f"no answer within {seconds:.0f} s" if timed_out else "the guest stopped"
        return f"{reason}; console tail:\n{tail}"

    def run(self, command: str, seconds: float = 60.0, alive=lambda: True) -> tuple[int, str]:
        """Run one shell command in the guest; its exit status and its output.

        The markers are printed with printf so the typed line never contains
        them, whatever the terminal echoes; stdin is /dev/null so a command
        cannot swallow the next one. Output goes through a file, so commands
        such as ls print for a pipe, not for the console terminal.
        """
        self.serial += 1
        tag = f"vt{self.serial}"
        with self.changed:
            start = len(self.buffer)
        line = (f"( {command} ) </dev/null >/tmp/vt.out 2>&1; rc=$?; "
                f"printf '@@%s-begin\\n' {tag}; cat /tmp/vt.out; "
                f"printf '@@%s-end %d\\n' {tag} $rc\n")
        self.sock.sendall(line.encode())
        end = self.wait_for(re.compile(rf"@@{tag}-end (\d+)".encode()), start, seconds, alive)
        begin = self.wait_for(re.compile(rf"@@{tag}-begin\r?\n".encode()), start, 1, alive)
        output = bytes(self.buffer[begin.end():end.start()]).decode(errors="replace")
        return int(end.group(1)), output.replace("\r", "")

    def close(self) -> None:
        """End the stream, let the reader write its last line, then close the log."""
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass  # the peer already closed it
        self.reader.join(10)
        self.sock.close()
        self.log.close()


class Machine:
    """A running guest: QEMU, its console, and the frame ports of eth0 and usb0."""

    def __init__(self, guest: Guest, out: Path, append: str = DEFAULT_APPEND,
                 interactive: bool = False):
        self.guest, self.out, self.append, self.interactive = guest, out, append, interactive
        self.process: subprocess.Popen | None = None
        self.console: Console | None = None
        self.eth = self.usb = None
        self.sockets = Path(tempfile.mkdtemp(prefix="vt-", dir=os.environ.get("XDG_RUNTIME_DIR")))
        try:
            self.eth = FramePort(self.sockets, "eth0")
            self.usb = FramePort(self.sockets, "usb0")
        except OSError:
            self.stop()
            raise

    def command(self) -> list[str]:
        """QEMU's command line for this guest: the console on stdio when interactive, else a socket."""
        console = (["-serial", "mon:stdio"] if self.interactive else
                   ["-chardev", f"socket,id=console,path={self.sockets / 'console'},server=on,wait=on",
                    "-serial", "chardev:console"])
        # romfile= gives the NICs no network-boot ROM: QEMU starts the kernel itself, and
        # a host without the iPXE ROMs (QEMU installed without recommends) still boots.
        return [QEMU, "-nodefaults", "-display", "none", "-no-reboot",
                "-machine", "virt,gic-version=3", "-cpu", "cortex-a53", "-smp", "4", "-m", "1024",
                "-accel", "tcg,thread=multi",
                "-kernel", str(self.guest.kernel), "-append", self.append,
                "-drive", f"file={self.guest.root_disk},format=raw,if=none,id=root,snapshot=on",
                "-device", "virtio-blk-pci,drive=root",
                "-netdev", self.eth.netdev("eth0"),
                "-device", f"virtio-net-pci,netdev=eth0,mac={ETH_MAC},speed=1000,duplex=full,romfile=",
                "-netdev", self.usb.netdev("usb0"),
                "-device", f"virtio-net-pci,netdev=usb0,mac={USB_MAC},romfile=",
                *console]

    def alive(self) -> bool:
        """Whether QEMU is still running."""
        return self.process is not None and self.process.poll() is None

    def start(self) -> None:
        """Start QEMU and connect its console; MachineError, with nothing left behind, if it cannot."""
        try:
            self.out.mkdir(parents=True, exist_ok=True)
            if self.interactive:
                self.process = subprocess.Popen(self.command())
                return
            with (self.out / "qemu.log").open("wb") as qemu_log:
                self.process = subprocess.Popen(self.command(), stdin=subprocess.DEVNULL,
                                                stdout=qemu_log, stderr=subprocess.STDOUT)
            self.console = Console(self.sockets / "console", self.out / "console.log", self.alive)
        except (OSError, MachineError) as error:
            # QEMU's own messages exist only once it ran; a program that cannot start has none.
            # Its status is read before stop(), which would end a QEMU still running.
            ran = "" if self.process is None else f" ({qemu_end(self.process.poll())}; {self.qemu_output()})"
            self.stop()
            raise MachineError(f"QEMU did not start: {error}{ran}") from None

    def qemu_output(self) -> str:
        """Where QEMU's own messages are: the terminal in interactive mode, qemu.log otherwise."""
        return "QEMU's reason is above" if self.interactive else f"see {self.out / 'qemu.log'}"

    def wait_ready(self, seconds: float) -> str:
        """Wait for the end of the guest's rcS; the kernel release it reports."""
        found = self.console.wait_for(READY, 0, seconds, self.alive)
        # Typed outside run(): stty acts on its stdin, which run() points at /dev/null.
        self.console.sock.sendall(b"stty -echo\n")
        rc, _ = self.console.run("true", 30, self.alive)
        if rc:
            raise MachineError("the guest's shell does not answer on its console")
        return found.group(1).decode()

    def run(self, command: str, seconds: float = 60.0) -> tuple[int, str]:
        """Run one shell command in the guest (Console.run); its exit status and output."""
        return self.console.run(command, seconds, self.alive)

    def stop(self) -> None:
        """Stop QEMU, close the console and the frame ports, remove the socket directory."""
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        if self.console is not None:
            self.console.close()
        for port in (self.eth, self.usb):
            if port is not None:
                port.close()
        shutil.rmtree(self.sockets, ignore_errors=True)

    def __enter__(self) -> "Machine":
        """Start the machine, unless start() already did; stop() runs on leaving."""
        if self.process is None:
            self.start()
        return self

    def __exit__(self, *_exc) -> None:
        """Stop the machine, whatever ended the block."""
        self.stop()
