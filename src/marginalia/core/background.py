"""Run slow work in a thread and get the result back on the main thread."""

import threading

from gi.repository import GLib


def run(work, done):
    """Call work() in a thread, then done(result, error) on the main thread."""
    def target():
        result = error = None
        try:
            result = work()
        except Exception as caught:
            error = caught
        GLib.idle_add(finish, result, error)

    def finish(result, error):
        done(result, error)
        return GLib.SOURCE_REMOVE

    threading.Thread(target=target, daemon=True).start()
