"""Let a maintenance command clean up when it is asked to stop.

Ctrl+C raises KeyboardInterrupt, and every step that stopped a service or
moved files puts them back on the way out. SIGTERM (systemd's time limit, a
shutdown, ``kill``) would end Python on the spot instead and leave the program
switched off. Here both do the same, once: the cleaning up itself is not
interrupted by a second Ctrl+C.

BananaWiki and BananaChat ship the same copy of this file.
"""

from __future__ import annotations

import contextlib
import signal
import sys
import threading
from collections.abc import Iterator

_SIGNALS = (signal.SIGINT, signal.SIGTERM)


def _stop(number: int, _frame: object) -> None:
    # Ignored, not handled: the commands that the cleaning up runs inherit that, so a second Ctrl+C spares them too.
    for each in _SIGNALS:
        signal.signal(each, signal.SIG_IGN)
    print("Stopping. What was under way is put back first; this can take a few minutes.", file=sys.stderr, flush=True)
    raise KeyboardInterrupt(signal.Signals(number).name)


@contextlib.contextmanager
def clean_stop() -> Iterator[None]:
    """Within it, SIGTERM stops the command as Ctrl+C does, and only the first of either counts."""
    if threading.current_thread() is not threading.main_thread():  # only the main thread may set handlers
        yield
        return
    before = {number: signal.signal(number, _stop) for number in _SIGNALS}
    try:
        yield
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)
