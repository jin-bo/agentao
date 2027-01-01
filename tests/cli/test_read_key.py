"""``cli/_keys.py::read_key`` against a real terminal.

A mocked ``readkey`` cannot find the bug this replaced: ``readchar`` blocked
after ``Esc`` until another character arrived.
"""

import os
import select
import subprocess
import sys
import time

import pytest

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX terminal")

_CHILD = """
import fcntl, signal, sys, termios
# Ctrl+C needs a controlling terminal, and a runner started in the background
# hands down an ignored SIGINT.
fcntl.ioctl(0, termios.TIOCSCTTY, 0)
signal.signal(signal.SIGINT, signal.default_int_handler)
from agentao.cli._keys import read_key
print("UP", flush=True)
if sys.argv[1] == "min0":
    left = termios.tcgetattr(0)
    left[6][termios.VMIN] = left[6][termios.VTIME] = 0
    termios.tcsetattr(0, termios.TCSANOW, left)
if sys.argv[1] == "late":
    sys.stdin.readline()
real = termios.tcsetattr
def tcsetattr(*a):
    real(*a)
    if a[1] == termios.TCSAFLUSH:
        print("READY", flush=True)
termios.tcsetattr = tcsetattr
try:
    print("GOT", ascii(read_key()), "END", flush=True)
except KeyboardInterrupt:
    print("GOT interrupt END", flush=True)
"""


class _Child:
    def __init__(self, mode="now"):
        self.fd, tty = os.openpty()
        self.proc = subprocess.Popen(
            [sys.executable, "-c", _CHILD, mode],
            stdin=tty, stdout=tty, stderr=tty, start_new_session=True,
        )
        os.close(tty)
        self.out = b""

    def until(self, marker: bytes, timeout: float) -> bool:
        end = time.monotonic() + timeout
        while marker not in self.out and time.monotonic() < end:
            if select.select([self.fd], [], [], 0.05)[0]:
                try:
                    self.out += os.read(self.fd, 4096)
                except OSError:  # the child closed the terminal
                    break
        return marker in self.out

    def send(self, data: bytes) -> None:
        os.write(self.fd, data)

    def close(self) -> None:
        self.proc.kill()
        self.proc.wait()
        os.close(self.fd)


@pytest.fixture
def child():
    made = []

    def make(mode="now"):
        made.append(_Child(mode))
        return made[-1]

    yield make
    for c in made:
        c.close()


@pytest.mark.parametrize("sent, got", [
    (b"\x1b", rb"'\x1b'"),
    (b"\x1b\x1b", rb"'\x1b'"),
    (b"\x1b[A", rb"'\x1b[A'"),
    (b"3", b"'3'"),
    ("中".encode(), rb"'\u4e2d'"),
    (b"\x03", b"interrupt"),
])
def test_one_key_press(child, sent, got):
    c = child()
    assert c.until(b"READY", 30), c.out
    c.send(sent)
    assert c.until(b"END", 10), c.out
    assert b"GOT " + got + b" END" in c.out


def test_a_key_typed_before_the_question_does_not_answer_it(child):
    c = child("late")
    assert c.until(b"UP", 30), c.out
    c.send(b"\n1")
    assert c.until(b"READY", 10), c.out
    assert not c.until(b"END", 0.5), "the early '1' was taken as the answer"
    c.send(b"3")
    assert c.until(b"GOT '3' END", 10), c.out


def test_a_terminal_left_at_min_0_still_waits_for_a_key(child):
    """The read returned nothing at once, and the menu answered itself."""
    c = child("min0")
    assert c.until(b"READY", 30), c.out
    assert not c.until(b"END", 0.5), c.out
    c.send(b"3")
    assert c.until(b"GOT '3' END", 10), c.out


@pytest.mark.parametrize("parts", [
    [b"\x1b", b"[", b"A"],
    # The rest of F5 and of Ctrl+Up must not be read as the key "5" or "1".
    [b"\x1b[1", b"5~"],
    [b"\x1b[", b"1", b";5A"],
    # Alt+Home, with Alt sent as one more Esc.
    [b"\x1b\x1b[", b"1~"],
])
def test_a_sequence_that_arrives_in_parts_is_one_key(monkeypatch, parts):
    import termios

    from agentao.cli import _keys

    parts, whole = list(parts), b"".join(parts).decode()
    monkeypatch.setattr(_keys.sys, "stdin", type("In", (), {"fileno": lambda self: 0})())
    monkeypatch.setattr(termios, "tcgetattr", lambda fd: [0, 0, 0, 0, 0, 0, [b"\0"] * 32])
    monkeypatch.setattr(termios, "tcsetattr", lambda *a: None)
    monkeypatch.setattr(_keys.os, "read", lambda fd, n: parts.pop(0))
    monkeypatch.setattr(_keys.select, "select", lambda r, *a: (r if parts else [], [], []))
    assert _keys.read_key() == whole


def test_a_sequence_whose_rest_is_late_is_esc(child):
    """Ignored instead, its rest ("1~" of Home) would be read as the key "1"."""
    c = child()
    assert c.until(b"READY", 30), c.out
    c.send(b"\x1b[")
    assert c.until(b"END", 10), c.out
    assert rb"GOT '\x1b' END" in c.out


def test_the_end_of_the_input_is_an_interrupt(monkeypatch):
    import termios

    from agentao.cli import _keys

    monkeypatch.setattr(_keys.sys, "stdin", type("In", (), {"fileno": lambda self: 0})())
    monkeypatch.setattr(termios, "tcgetattr", lambda fd: [0, 0, 0, 0, 0, 0, [b"\0"] * 32])
    monkeypatch.setattr(termios, "tcsetattr", lambda *a: None)
    monkeypatch.setattr(_keys.os, "read", lambda fd, n: b"")
    with pytest.raises(KeyboardInterrupt):
        _keys.read_key()


def test_windows_discards_keys_typed_before_the_question(monkeypatch):
    from types import SimpleNamespace

    from agentao.cli import _keys

    early, later = ["1", "\x1b"], ["3"]
    monkeypatch.setattr(_keys, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(_keys, "msvcrt", SimpleNamespace(
        kbhit=lambda: bool(early), getwch=lambda: early.pop(0),
    ), raising=False)
    monkeypatch.setattr(_keys, "readchar", SimpleNamespace(
        readkey=lambda: (early or later).pop(0),
    ), raising=False)
    assert _keys.read_key() == "3"
