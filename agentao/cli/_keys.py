"""``read_key`` — one key press for the CLI's single-key menus.

Not ``readchar.readkey()`` on POSIX: after ``Esc`` it blocks until another
character arrives and returns the two as one key, so ``Esc`` alone did
nothing and the next key was lost.

Not prompt_toolkit's input layer either: its raw mode is set with
``TCSANOW``, which keeps characters typed earlier. A ``1`` typed while the
agent was running would then approve the request that appears next.
"""

from __future__ import annotations

import os
import re
import sys

if sys.platform == "win32":
    import msvcrt

    import readchar
else:
    import select
    import termios

ESC = "\x1b"

# How long the rest of an escape sequence (an arrow key) may take to arrive.
# When it is late, the key counts as ``Esc``, which every menu takes as "no".
_ESCAPE_WAIT_S = 0.1

# A sequence that is not complete yet. Parameters count: the rest of a split
# F5 (``ESC [ 1`` + ``5 ~``) would otherwise be read as the key ``5``. Some
# terminals send Alt as one more ``ESC`` in front.
_INCOMPLETE = re.compile(rb"\x1b{1,2}(?:O|\[[0-?]*[ -/]*)?")


def read_key() -> str:
    """Wait for one key press and return it.

    An escape sequence comes back whole, so an arrow key never equals
    :data:`ESC`. Ctrl+C raises ``KeyboardInterrupt``; so does the end of the
    input, because nobody is left to answer. Characters typed before the call
    are discarded.
    """
    if sys.platform == "win32":
        # ``getwch`` returns ``Esc`` at once, but it also returns keys typed
        # earlier, which ``TCSAFLUSH`` discards below.
        while msvcrt.kbhit():
            msvcrt.getwch()
        return readchar.readkey()

    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    mode = termios.tcgetattr(fd)
    mode[3] &= ~(termios.ICANON | termios.ECHO)
    # Wait for a key. A terminal that another program left at ``min 0`` would
    # return nothing at once, which reads as the end of the input.
    mode[6][termios.VMIN], mode[6][termios.VTIME] = 1, 0
    try:
        termios.tcsetattr(fd, termios.TCSAFLUSH, mode)
        data = os.read(fd, 64)
        while _INCOMPLETE.fullmatch(data) and select.select([fd], [], [], _ESCAPE_WAIT_S)[0]:
            more = os.read(fd, 64)
            if not more:
                break
            data += more
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)

    if not data or data[:1] == b"\x03":
        raise KeyboardInterrupt
    if data[:1] == b"\x1b":
        # Only Esc, pressed or held: one Esc. So is a sequence whose rest is
        # late: a menu that ignored it would read that rest as a key.
        if not data.strip(b"\x1b") or _INCOMPLETE.fullmatch(data):
            return ESC
        return data.decode("utf-8", "replace")
    return data.decode("utf-8", "replace")[0]
