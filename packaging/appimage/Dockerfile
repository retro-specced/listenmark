# Builds the AppImage on Debian 13, the oldest system with a new enough GTK, so
# that it also runs on newer ones. Use build.sh.
FROM debian:trixie-slim AS base
ENV DEBIAN_FRONTEND=noninteractive
RUN sed -i 's/^Types: deb$/Types: deb deb-src/' /etc/apt/sources.list.d/debian.sources

FROM base AS whisper
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends \
    git ca-certificates cmake ninja-build g++ glslc spirv-headers libvulkan-dev >/dev/null
ARG WHISPER_COMMIT
RUN git init -q /w && cd /w && git fetch -q --depth 1 https://github.com/ggml-org/whisper.cpp "$WHISPER_COMMIT" \
  && git checkout -q FETCH_HEAD && test "$(git rev-parse HEAD)" = "$WHISPER_COMMIT"
# Not tuned for the building computer, or it would crash on others.
RUN cd /w && cmake -G Ninja -B b -DGGML_VULKAN=ON -DGGML_NATIVE=OFF -DBUILD_SHARED_LIBS=OFF \
    -DWHISPER_BUILD_TESTS=OFF -DCMAKE_BUILD_TYPE=Release >/dev/null \
  && ninja -C b whisper-cli >/dev/null && strip b/bin/whisper-cli
RUN mkdir -p /out/doc && cp /w/b/bin/whisper-cli /out/ && cp /w/LICENSE /out/doc/

# Audio only. The full ffmpeg brings a hundred megabytes of video code.
FROM base AS ffmpeg
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends \
    dpkg-dev gcc libc6-dev make nasm pkgconf zlib1g-dev >/dev/null
ARG STAMP
RUN mkdir /f && cd /f && apt-get update -qq && apt-get source -qq ffmpeg >/dev/null && mv ffmpeg-*/ src
RUN cd /f/src && ./configure --prefix=/usr --enable-shared --disable-static --disable-everything \
    --disable-autodetect --disable-doc --disable-network --disable-ffplay --enable-zlib --disable-debug \
    --enable-demuxer=mp3,aac,mov,ogg,flac,wav,w64,aiff,caf,matroska,mpegts,asf,amr,ac3,eac3 \
    --enable-decoder='mp3*,aac*,vorbis,opus,flac,alac,wma*,amr*,ac3*,eac3,pcm*,adpcm_ms,adpcm_ima_wav' \
    --enable-parser=mpegaudio,aac,aac_latm,vorbis,opus,flac,ac3 --enable-bsf=aac_adtstoasc \
    --enable-encoder=pcm_s16le --enable-muxer=wav,pcm_s16le --enable-protocol=file,pipe \
    --enable-filter=aresample,aformat,asplit,aeval,anull,atrim >/dev/null \
  && make -s -j"$(nproc)" >/dev/null 2>&1 && make -s install DESTDIR=/out >/dev/null \
  && mkdir /out/doc && cp COPYING.LGPLv2.1 LICENSE.md /out/doc/ && head -1 debian/changelog > /out/doc/version

# GTK 4.18 asks for any version of a display protocol, also ones newer than itself, and
# crashes on KDE 6.8. Newer GTK limits the version, which is what the sed does here.
FROM base AS gtk
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends dpkg-dev >/dev/null
ARG STAMP
RUN apt-get update -qq && apt-get build-dep -y -qq --no-install-recommends gtk4 >/dev/null
RUN mkdir /g && cd /g && apt-get source -qq gtk4 >/dev/null && mv gtk4-*/ src && cd src \
  && f=gdk/wayland/gdkdisplay-wayland.c \
  && sed -i 's/&zwp_linux_dmabuf_v1_interface, version);/\&zwp_linux_dmabuf_v1_interface, MIN (version, 5));/' $f \
  && grep -q 'dmabuf_v1_interface, MIN (version, 5)' $f \
  && meson setup b --prefix=/usr --libdir=lib/x86_64-linux-gnu --buildtype=release -Dintrospection=disabled \
    -Dmedia-gstreamer=disabled -Dprint-cups=disabled -Dbuild-demos=false -Dbuild-examples=false \
    -Dbuild-tests=false -Dbuild-testsuite=false -Dx11-backend=true -Dwayland-backend=true >/dev/null \
  && ninja -C b >/dev/null \
  && mkdir /out && cp -L b/gtk/libgtk-4.so.1 /out/ && dpkg-parsechangelog -S Version > /out/version

FROM base AS app
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends \
    meson blueprint-compiler libgtk-4-dev libadwaita-1-dev gettext binutils patchelf squashfs-tools desktop-file-utils \
    appstream python3-pytest ffmpeg >/dev/null
# Changes daily, so that a new build picks up security updates.
ARG STAMP
RUN apt-get update -qq && apt-get upgrade -y -qq >/dev/null && apt-get install -y -qq --no-install-recommends \
    python3 python3-gi python3-feedparser gir1.2-adw-1 gir1.2-soup-3.0 gir1.2-gstreamer-1.0 \
    gir1.2-gst-plugins-base-1.0 gstreamer1.0-plugins-base gstreamer1.0-plugins-good gstreamer1.0-libav \
    gstreamer1.0-pulseaudio gstreamer1.0-alsa glib-networking dconf-gsettings-backend librsvg2-common webp-pixbuf-loader \
    adwaita-icon-theme shared-mime-info libvulkan1 libgomp1 >/dev/null
COPY --from=whisper /out /whisper
COPY --from=ffmpeg /out /ffmpeg
COPY --from=gtk /out /gtk
COPY . /src
RUN cd /src && meson setup /build --prefix=/usr >/dev/null && meson test -C /build --print-errorlogs \
  && DESTDIR=/AppDir meson install -C /build --quiet
FROM app AS packed
RUN python3 /src/packaging/appimage/collect.py /AppDir
ARG RUNTIME_SHA256
ADD --checksum=sha256:${RUNTIME_SHA256} \
    https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64 /runtime
RUN mksquashfs /AppDir /fs -comp zstd -Xcompression-level 19 -b 256K -root-owned -noappend -quiet -no-progress \
  && mkdir /out && cat /runtime /fs > /out/Listenmark-x86_64.AppImage && chmod 755 /out/Listenmark-x86_64.AppImage \
  && cp /AppDir/usr/share/doc/listenmark/BUNDLED.txt /out/

FROM scratch
COPY --from=packed /out /
