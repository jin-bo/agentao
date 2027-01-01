"""The answer as it streams when Markdown is off.

Two facts that used to share one flag: whether the cursor is still at the end
of a streamed line, and what the latest model call has shown. A tool, a notice
or an approval ends the line. It does not undo what was shown: a turn that
stops at the iteration limit returns the text it already streamed.
"""

from __future__ import annotations

import sys

from ..security.stream_text import StreamTextSanitizer
from ..security.terminal_text import sanitize_terminal_text


def _clean(text: str) -> str:
    """Whole text, cleaned the way the stream cleans its pieces."""
    sanitizer = StreamTextSanitizer()
    return sanitize_terminal_text(sanitizer.feed(text) + sanitizer.flush())


class PlainStream:
    """What one turn has streamed. A new turn starts a new one."""

    def __init__(self) -> None:
        self.line_open = False
        self._shown = ""  # by the latest model call that wrote text
        self._sanitizer: StreamTextSanitizer | None = None  # None between calls

    def write(self, chunk: str) -> None:
        if self._sanitizer is None:
            self._sanitizer = StreamTextSanitizer()
            self._shown = ""
        self._put(self._sanitizer.feed(chunk))

    def _put(self, text: str) -> None:
        # The stream sanitizer holds back an emoji sequence cut in two; it does
        # not remove control characters. Neither replaces the other.
        text = sanitize_terminal_text(text)
        if not text:
            return
        self._shown += text
        sys.stdout.write(text if self.line_open else "\n" + text)
        self.line_open = True
        sys.stdout.flush()

    def close_line(self) -> bool:
        """End the open line, if there is one. Return whether there was."""
        if self._sanitizer is not None:
            self._put(self._sanitizer.flush())
        if not self.line_open:
            return False
        self.line_open = False
        sys.stdout.write("\n")
        sys.stdout.flush()
        return True

    def end_call(self) -> None:
        """The model call is over, or will be retried: the next text is new.

        What a failed try held back goes with it. Call :meth:`close_line`
        first to show it.
        """
        self._sanitizer = None

    def rest_of(self, response: str) -> str:
        """The part of the turn's returned text that is not on screen yet."""
        text = _clean(response).strip()
        shown = self._shown.strip()
        if text == shown:
            return ""
        rest = text[len(shown):]
        # Only after whole words: a rewrite of "No" can start with "Not".
        if shown and text.startswith(shown) and rest[0].isspace():
            return rest.strip()
        return text
