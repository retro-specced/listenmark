Name:           listenmark
Version:        0.2.1
Release:        1%{?dist}
Summary:        Read along with podcasts and take notes
License:        GPL-3.0-or-later
URL:            https://github.com/retro-specced/listenmark
Source0:        %{url}/archive/v%{version}/%{name}-%{version}.tar.gz
BuildArch:      noarch

BuildRequires:  meson >= 1.0
BuildRequires:  blueprint-compiler
BuildRequires:  pkgconfig(gtk4) >= 4.18
BuildRequires:  pkgconfig(libadwaita-1) >= 1.7
BuildRequires:  glib2-devel
BuildRequires:  python3-devel
BuildRequires:  python3-gobject
BuildRequires:  python3-feedparser
BuildRequires:  python3-pytest
BuildRequires:  libsoup3
BuildRequires:  desktop-file-utils
BuildRequires:  appstream
BuildRequires:  /usr/bin/ffmpeg

Requires:       gtk4 >= 4.18
Requires:       libadwaita >= 1.7
Requires:       libsoup3
Requires:       hicolor-icon-theme
Requires:       python3-gobject
Requires:       python3-feedparser
Requires:       gstreamer1-plugins-base
Requires:       gstreamer1-plugins-good
Requires:       /usr/bin/ffmpeg
Requires:       /usr/bin/ffprobe
Recommends:     gstreamer1-plugin-libav
# whisper-cli is found at run time. Fedora's whisper-cpp package has only the
# library, so the README explains how to build the program.

%description
Listenmark plays podcasts and transcribes them on your own computer with
whisper.cpp. The transcript follows the audio word by word, and any part of it
can become a formatted, tagged note.

%prep
%autosetup

%build
%meson
%meson_build

%install
%meson_install
# Meson may find python3 through /usr/sbin, which no package provides.
%py3_shebang_fix %{buildroot}%{_bindir}/%{name}
%py_byte_compile %{python3} %{buildroot}%{_datadir}/%{name}

%check
%meson_test

%files
%license LICENSE
%doc README.md
%{_bindir}/listenmark
%{_datadir}/listenmark/
%{_datadir}/applications/io.github.retro_specced.Listenmark.desktop
%{_datadir}/metainfo/io.github.retro_specced.Listenmark.metainfo.xml
%{_datadir}/glib-2.0/schemas/io.github.retro_specced.Listenmark.gschema.xml
%{_datadir}/icons/hicolor/*/apps/io.github.retro_specced.Listenmark*.svg

%changelog
* Thu Dec 31 2026 Gerald Castillo - 0.2.1-1
- Fix the window freezing while many podcasts refresh

* Thu Dec 24 2026 Gerald Castillo - 0.2.0-1
- Download Whisper models from Preferences
- Suggest a model for the computer

* Wed Dec 23 2026 Gerald Castillo - 0.1.2-1
- New icon that is easier to recognise at small sizes

* Wed Dec 16 2026 Gerald Castillo - 0.1.1-1
- Fix searching for podcasts by name

* Wed Dec 16 2026 Gerald Castillo - 0.1.0-1
- First version
