"""HTTP through libsoup, without blocking the interface."""

import os

from gi.repository import Gio, GLib, Soup

from .. import VERSION

CHUNK = 256 * 1024
MAX_DOWNLOAD = 8 << 30
RETRY_SECONDS = 3


class HttpError(Exception):
    pass


def _explain(error: GLib.Error) -> str:
    if error.matches(Gio.resolver_error_quark(), Gio.ResolverError.NOT_FOUND) or error.matches(
            Gio.resolver_error_quark(), Gio.ResolverError.TEMPORARY_FAILURE):
        return "The server could not be found. Check your internet connection."
    if error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.TIMED_OUT):
        return "The server took too long to answer."
    return error.message


class Http:
    def __init__(self):
        self._session = Soup.Session(user_agent=f"Listenmark/{VERSION}", timeout=30,
                                     idle_timeout=30, max_conns_per_host=4)

    def get(self, url: str, done, headers: dict | None = None, limit: int = 8 << 20,
            cancellable: Gio.Cancellable | None = None):
        """done(status, body, response_headers, error). Gives up beyond limit bytes.

        done is not called after a cancellation.
        """
        message = Soup.Message.new("GET", url)
        if message is None:
            GLib.idle_add(lambda: done(0, b"", {}, HttpError("This address is not valid.")) and False)
            return
        for name, value in (headers or {}).items():
            message.get_request_headers().append(name, value)

        body = bytearray()

        def fail(error: GLib.Error):
            if not error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.CANCELLED):
                done(0, b"", {}, HttpError(_explain(error)))

        def opened(session, result):
            try:
                stream = session.send_finish(result)
            except GLib.Error as error:
                return fail(error)
            stream.read_bytes_async(CHUNK, GLib.PRIORITY_DEFAULT, cancellable, read)

        def read(stream, result):
            try:
                data = stream.read_bytes_finish(result).get_data()
            except GLib.Error as error:
                return fail(error)
            if data:
                # Counted after decompression, so a small reply cannot grow without end.
                body.extend(data)
                if len(body) > limit:
                    stream.close_async(GLib.PRIORITY_DEFAULT, None, None)
                    return done(0, b"", {}, HttpError("The server sent far too much data."))
                return stream.read_bytes_async(CHUNK, GLib.PRIORITY_DEFAULT, cancellable, read)
            stream.close_async(GLib.PRIORITY_DEFAULT, None, None)
            status = message.get_status()
            response = message.get_response_headers()
            found = {n: response.get_one(n) or "" for n in ("ETag", "Last-Modified")}
            error = None if status in (200, 304) else HttpError(f"The server answered with error {int(status)}.")
            done(int(status), bytes(body), found, error)

        self._session.send_async(message, GLib.PRIORITY_DEFAULT, cancellable, opened)

    def download(self, url: str, path: str, progress, done, limit: int = MAX_DOWNLOAD,
                 retries: int = 0) -> Gio.Cancellable:
        """Stream to a file. progress(received, total); done(error or None).

        With retries, a lost connection is picked up where it broke. Only use that for
        files whose contents are checked afterwards.

        A cancelled download ends with an HttpError that has no text.
        """
        cancellable = Gio.Cancellable()
        partial = path + ".part"
        state = {"received": 0, "file": None, "retries": retries}

        def finish(error):
            if state["file"]:
                state["file"].close()
            if error is None:
                os.replace(partial, path)
            elif os.path.exists(partial):
                os.unlink(partial)
            done(error)

        def fail(error: GLib.Error):
            cancelled = error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.CANCELLED)
            if not cancelled and try_again():
                return
            finish(HttpError("" if cancelled else _explain(error)))

        def try_again() -> bool:
            if not state["retries"]:
                return False
            state["retries"] -= 1
            GLib.timeout_add_seconds(RETRY_SECONDS, lambda: start() and False)
            return True

        def opened(session, result):
            try:
                stream = session.send_finish(result)
            except GLib.Error as error:
                return fail(error)
            message = session.get_async_result_message(result)
            headers = message.get_response_headers()
            if state["received"] and message.get_status() == Soup.Status.PARTIAL_CONTENT:
                ok, first, _last, _total = headers.get_content_range()
                if not ok or first != state["received"]:
                    return finish(HttpError("The server sent the wrong part of the file."))
                stream.read_bytes_async(CHUNK, GLib.PRIORITY_DEFAULT_IDLE, cancellable, read)
                return
            if message.get_status() != Soup.Status.OK:
                return finish(HttpError(f"The server answered with error {int(message.get_status())}."))
            state["total"], state["received"] = headers.get_content_length(), 0
            try:
                if state["file"]:
                    state["file"].close()
                state["file"] = open(partial, "wb")
            except OSError as error:
                return finish(HttpError(f"The file could not be saved: {error.strerror}."))
            stream.read_bytes_async(CHUNK, GLib.PRIORITY_DEFAULT_IDLE, cancellable, read)

        def read(stream, result):
            try:
                data = stream.read_bytes_finish(result).get_data()
            except GLib.Error as error:
                return fail(error)
            if not data:
                if state["total"] and state["received"] < state["total"]:
                    if try_again():
                        return
                    return finish(HttpError("The download was cut short."))
                return finish(None)
            try:
                state["file"].write(data)
            except OSError as error:
                return finish(HttpError(f"The file could not be saved: {error.strerror}."))
            state["received"] += len(data)
            if state["received"] > limit:
                cancellable.cancel()
                return finish(HttpError("The file is larger than it should be."))
            progress(state["received"], state["total"])
            stream.read_bytes_async(CHUNK, GLib.PRIORITY_DEFAULT_IDLE, cancellable, read)

        def start():
            if cancellable.is_cancelled():
                return finish(HttpError(""))
            message = Soup.Message.new("GET", url)
            if state["received"]:
                message.get_request_headers().set_range(state["received"], -1)
            self._session.send_async(message, GLib.PRIORITY_DEFAULT, cancellable, opened)

        if Soup.Message.new("GET", url) is None:
            GLib.idle_add(lambda: done(HttpError("This address is not valid.")) and False)
        else:
            start()
        return cancellable
