"""Starts Listenmark inside its AppImage.

The bundled GTK and GStreamer are told where their parts are through environment
variables. Those are only set while they load, then put back, because the browser and
other programs that Listenmark opens would inherit them and break.
"""

import ctypes
import os
import signal
import sys
from pathlib import Path

USR = Path(__file__).resolve().parents[2]
LIB, TOOLS = USR / "lib", USR / "libexec/listenmark"
APP_ID = "io.github.retro_specced.Listenmark"


def _settings() -> dict[str, str]:
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "listenmark"
    cache.mkdir(parents=True, exist_ok=True)
    # The AppImage is mounted somewhere else each time, so this list has to be too.
    loaders = cache / "appimage-loaders.cache"
    loaders.write_text((LIB / "loaders/loaders.cache").read_text().replace("@LOADERS@", str(LIB / "loaders")))
    shared = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    return {
        "GI_TYPELIB_PATH": str(LIB / "girepository-1.0"),
        "GIO_MODULE_DIR": str(LIB / "gio/modules"),
        "GDK_PIXBUF_MODULE_FILE": str(loaders),
        "GSETTINGS_SCHEMA_DIR": str(USR / "share/glib-2.0/schemas"),
        "GST_PLUGIN_SYSTEM_PATH_1_0": str(LIB / "gstreamer-1.0"),
        "GST_PLUGIN_PATH_1_0": "",
        "GST_PLUGIN_SCANNER_1_0": str(TOOLS / "gst-plugin-scanner"),
        "GST_REGISTRY_1_0": str(cache / "appimage-gstreamer.bin"),
        "GTK_PATH": "",
        "XDG_DATA_DIRS": f"{USR / 'share'}:{shared}",
    }


def prepare():
    # Nothing from the computer's own Python.
    sys.path[:] = [p for p in sys.path if Path(p).is_relative_to(USR)]
    sys.path[:0] = [str(USR / "share/listenmark"), str(LIB / "python3/dist-packages")]
    try:
        ctypes.CDLL("libvulkan.so.1", ctypes.RTLD_GLOBAL)
    except OSError:
        ctypes.CDLL(str(TOOLS / "vulkan/libvulkan.so.1"), ctypes.RTLD_GLOBAL)

    before = dict(os.environ)
    settings = _settings()
    os.environ.update(settings)
    import gi
    for name, version in (("Gtk", "4.0"), ("Adw", "1"), ("Gst", "1.0"), ("Soup", "3.0")):
        gi.require_version(name, version)
    from gi.repository import Adw, GdkPixbuf, Gio, GLib, Gst, Gtk

    # Each of these makes its library read the settings now.
    GLib.get_system_data_dirs()
    Gio.content_type_guess("picture.svg", None)
    Gio.Settings(schema_id=APP_ID).get_int("skip-back")
    GdkPixbuf.Pixbuf.get_formats()
    Gst.init(None)
    Gtk.init_check()
    tls = Gio.TlsBackend.get_default()
    # Debian's place for the trusted certificates. Other systems keep them elsewhere.
    if not os.path.exists("/etc/ssl/certs/ca-certificates.crt"):
        for path in ("/etc/pki/tls/certs/ca-bundle.crt", "/etc/ssl/ca-bundle.pem", "/etc/ssl/cert.pem"):
            if os.path.exists(path):
                tls.set_default_database(Gio.TlsFileDatabase.new(path))
                break

    for name in settings:
        os.environ.pop(name)
        if name in before:
            os.environ[name] = before[name]
    os.environ["PATH"] = f"{TOOLS}:{os.environ.get('PATH', '/usr/bin:/bin')}"
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    os.environ["LISTENMARK_SETTINGS_FILE"] = str(config / "listenmark/settings.ini")
    os.environ["LISTENMARK_BUNDLED_WHISPER"] = str(TOOLS / "whisper/whisper-cli")
    Gio.Resource.load(str(USR / f"share/listenmark/{APP_ID}.gresource"))._register()


if __name__ == "__main__":
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    prepare()
    from listenmark.application import Application
    sys.exit(Application().run(sys.argv))
