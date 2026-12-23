"""Fills the AppImage with everything Listenmark needs. Runs inside the build container."""

import re
import shutil
import subprocess
import sys
from pathlib import Path

APP = Path(sys.argv[1])
USR, LIB, SYS = APP / "usr", APP / "usr/lib", Path("/usr/lib/x86_64-linux-gnu")
TOOLS = USR / "libexec/listenmark"

# These must come from the computer itself. They belong to its graphics driver,
# display or C library, and copies from here could stop those from loading.
HOST = re.compile(r"(ld-linux-x86-64|lib(c|m|dl|rt|pthread|resolv|util|anl|nss_\w+|stdc\+\+|gcc_s"
                  r"|GL|EGL|GLX|GLdispatch|OpenGL|GLESv2|drm|gbm|vulkan|X11|X11-xcb|xcb(-\w+)?|xshmfence"
                  r"|wayland-client|asound|z|expat|fontconfig|freetype|harfbuzz))\.so")
PLUGINS = """alsa app audioconvert audiofx audioparsers audioresample autodetect coreelements flac icydemux
    id3demux isomp4 libav mpg123 ogg opus playback pulseaudio soup typefindfunctions volume vorbis
    wavparse gio""".split()

used = set()


def copy(source: Path, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    used.add(source)
    return Path(shutil.copy(source, folder / source.name))


def tree(source: str, target: Path, *skip: str):
    shutil.copytree(source, target, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__", *skip))
    used.add(Path(source))


# The Fedora package's start script has fixed paths in it.
(USR / "bin/listenmark").unlink()
shutil.copy("/src/packaging/appimage/start.py", USR / "share/listenmark/start.py")

# Our own ffmpeg replaces Debian's, also for GStreamer.
own = Path("/ffmpeg/usr")
for path in (own / "lib").glob("lib*.so.??"):
    shutil.copy(path, SYS / path.name)
# So does our GTK. It must be the same version as the Debian package's descriptions.
installed = subprocess.run(["dpkg-query", "-W", "-f", "${source:Version}", "libgtk-4-1"],
                           capture_output=True, text=True, check=True).stdout
assert installed == Path("/gtk/version").read_text().strip(), installed
shutil.copy("/gtk/libgtk-4.so.1", (SYS / "libgtk-4.so.1").resolve())
binaries = [copy(own / "bin" / name, TOOLS) for name in ("ffmpeg", "ffprobe")]
whisper = copy(Path("/whisper/whisper-cli"), TOOLS / "whisper")
binaries.append(whisper.rename(whisper.with_name("whisper-main")))
wrapper = TOOLS / "whisper/whisper-cli"
wrapper.write_text("""#!/bin/sh
# Whisper needs the Vulkan loader even to run on the processor. Use the computer's
# own, and the one in here only if there is none.
HERE="$(dirname "$(readlink -f "$0")")"
if ! { ldconfig -p || /sbin/ldconfig -p; } 2>/dev/null | grep -q 'libvulkan\\.so\\.1 .*x86-64'; then
  export LD_LIBRARY_PATH="$HERE/../vulkan${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
fi
exec "$HERE/whisper-main" "$@"
""")
wrapper.chmod(0o755)
copy(SYS / "libvulkan.so.1", TOOLS / "vulkan")

python = next(p for p in Path("/usr/bin").glob("python3.*") if re.fullmatch(r"python3\.\d+", p.name))
binaries.append(copy(python, USR / "bin").rename(USR / "bin/python3"))
tree(f"/usr/lib/{python.name}", LIB / python.name, "test", "idlelib", "tkinter", "ensurepip", "lib2to3",
     "config-*", "EXTERNALLY-MANAGED", "sitecustomize.py")
for name in ("gi", "feedparser", "sgmllib.py"):
    source = Path("/usr/lib/python3/dist-packages") / name
    if source.is_dir():
        tree(str(source), LIB / "python3/dist-packages" / name)
    else:
        copy(source, LIB / "python3/dist-packages")
binaries += (LIB / python.name).rglob("*.so")
binaries += (LIB / "python3").rglob("*.so")

for name in PLUGINS:
    binaries.append(copy(SYS / f"gstreamer-1.0/libgst{name}.so", LIB / "gstreamer-1.0"))
binaries.append(copy(SYS / "gstreamer1.0/gstreamer-1.0/gst-plugin-scanner", TOOLS))
for name in ("gnutls", "dconfsettings"):  # secure connections, and the desktop's settings
    binaries.append(copy(next((SYS / "gio/modules").glob(f"lib*{name}.so")), LIB / "gio/modules"))
for loader in (SYS / "gdk-pixbuf-2.0/2.10.0/loaders").glob("*.so"):
    binaries.append(copy(loader, LIB / "loaders"))
cache = subprocess.run([str(SYS / "gdk-pixbuf-2.0/gdk-pixbuf-query-loaders")], capture_output=True,
                       text=True, check=True).stdout
(LIB / "loaders/loaders.cache").write_text(
    cache.replace(str(SYS / "gdk-pixbuf-2.0/2.10.0/loaders"), "@LOADERS@"))
tree(str(SYS / "girepository-1.0"), LIB / "girepository-1.0")
tree("/usr/share/icons/Adwaita", USR / "share/icons/Adwaita", "cursors")
for name in ("mime.cache", "magic", "globs2", "aliases", "subclasses", "icons", "generic-icons", "types"):
    copy(Path("/usr/share/mime") / name, USR / "share/mime")  # to recognise pictures
for schema in Path("/usr/share/glib-2.0/schemas").glob("org.gtk.gtk4.*.xml"):
    copy(schema, USR / "share/glib-2.0/schemas")
subprocess.run(["glib-compile-schemas", str(USR / "share/glib-2.0/schemas")], check=True)

# Libraries that the interface descriptions load by name.
wanted = [SYS / name for name in set(re.findall(
    r"lib[\w.+-]+\.so\.\d+", " ".join(p.read_bytes().decode("latin-1") for p in (
        LIB / "girepository-1.0").glob("*.typelib") if re.match(
            r"(Gtk|Gdk|GdkPixbuf|Gsk|Adw|Gio|GLib|GObject|GModule|Gst|GstBase|GstAudio|GstVideo|GstTag|GstPbutils"
            r"|Soup|Pango|PangoCairo|HarfBuzz|Graphene|cairo|freetype2)-", p.name)))) if (SYS / name).exists()]
seen = {}
for source in [*wanted, *map(Path, binaries)]:
    if source in wanted and not HOST.match(source.name):
        seen[source.name] = source
    for name, found in re.findall(r"(\S+) => (/\S+)", subprocess.run(
            ["ldd", str(source)], capture_output=True, text=True).stdout):
        if not HOST.match(name):
            seen[name] = Path(found)
for name, source in seen.items():
    used.add(source)
    binaries.append(Path(shutil.copy(source, LIB / name)))

# Each file finds the bundled libraries by its own position, so no setting is
# needed that other programs would inherit.
for path in binaries:
    path.chmod(0o755)
    subprocess.run(["strip", "--strip-unneeded", str(path)], check=False, stderr=subprocess.DEVNULL)
    if path.name != "whisper-main":
        up = "/".join([".."] * len(path.parent.relative_to(LIB).parts)) if path.is_relative_to(LIB) else \
            "/".join([".."] * len(path.parent.relative_to(USR).parts)) + "/lib"
        subprocess.run(["patchelf", "--force-rpath", "--set-rpath", f"$ORIGIN/{up}".rstrip("/"), str(path)], check=True)
subprocess.run([str(USR / "bin/python3"), "-I", "-m", "compileall", "-q", "--invalidation-mode", "unchecked-hash",
                str(LIB / python.name), str(LIB / "python3"), str(USR / "share/listenmark")], check=False)

# The front of the AppImage: start file, menu entry and icon.
ID = "io.github.retro_specced.Listenmark"
run = APP / "AppRun"
run.write_text('#!/bin/sh\nHERE="$(dirname "$(readlink -f "$0")")"\n'
               'exec "$HERE/usr/bin/python3" -I "$HERE/usr/share/listenmark/start.py" "$@"\n')
run.chmod(0o755)
shutil.copy(USR / f"share/applications/{ID}.desktop", APP)
shutil.copy(USR / f"share/icons/hicolor/scalable/apps/{ID}.svg", APP)
(APP / ".DirIcon").symlink_to(f"{ID}.svg")

# What is inside, for licences and for checking security updates.
packages = set()
for path in used:
    for form in {str(path), str(path.resolve()), str(path.resolve()).removeprefix("/usr")}:
        answer = subprocess.run(["dpkg-query", "-S", form], capture_output=True, text=True).stdout
        packages |= {p.strip() for line in answer.splitlines() for p in line.split(": ")[0].split(",")}
docs = USR / "share/doc"
lines = []
packages = {p for p in packages if re.fullmatch(r"[a-z0-9][a-z0-9+.-]+(:\w+)?", p)}
for package in sorted(p for p in packages if not re.match(r"lib(av|sw)[a-z]+\d", p)):
    version, source = subprocess.run(["dpkg-query", "-W", "-f", "${Version}\t${source:Package} ${source:Version}",
                                      package], capture_output=True, text=True).stdout.split("\t")
    short = package.split(":")[0]
    lines.append(f"{short} {version} (source: {source})")
    notice = Path(f"/usr/share/doc/{short}/copyright")
    if notice.exists():
        (docs / short).mkdir(parents=True, exist_ok=True)
        shutil.copy(notice, docs / short)
shutil.copytree("/ffmpeg/doc", docs / "ffmpeg", dirs_exist_ok=True)
shutil.copytree("/whisper/doc", docs / "whisper.cpp", dirs_exist_ok=True)
(docs / "listenmark").mkdir(parents=True, exist_ok=True)
shutil.copy("/src/LICENSE", docs / "listenmark")
(docs / "listenmark/BUNDLED.txt").write_text(
    "This AppImage contains Listenmark, whisper.cpp 1.9.6 (https://github.com/ggml-org/whisper.cpp), "
    f"an audio-only build of {(docs / 'ffmpeg/version').read_text().split(';')[0]},\n"
    "the AppImage runtime 20251108 (https://github.com/AppImage/type2-runtime),\n"
    "and the Debian packages below, with a one-line change to GTK. Their licences are in usr/share/doc. Their source code is at\n"
    "https://snapshot.debian.org and the recipe for this file is in packaging/appimage of\n"
    "https://github.com/retro-specced/listenmark.\n\n" + "\n".join(lines) + "\n")

missing = sorted({line.strip() for path in binaries for line in subprocess.run(
    ["ldd", str(path)], capture_output=True, text=True).stdout.splitlines() if "not found" in line})
assert not missing, missing
print(f"{len(lines)} packages, {len(binaries)} programs and libraries")
