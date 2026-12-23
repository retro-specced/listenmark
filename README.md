# Listenmark

A podcast app for GNOME/GTK that transcribes episodes on your own computer,
highlights each word as it is spoken, and turns any part of the transcript into
a formatted, tagged note.

![A transcript following the audio, with the current word lit up](docs/transcript.png)

![A note made from two parts of the transcript, in dark mode](docs/note.png)

## Install it

- **Fedora 45:** the package below is the best choice. It is tiny and `dnf` looks after it, but
  you build whisper.cpp yourself. See [Set it up on Fedora](#set-it-up-on-fedora).
- **Other Linux systems:** use the [AppImage](#use-the-appimage). Everything is inside, including
  whisper.cpp with graphics card support.

Without whisper.cpp or a model you can still subscribe, play and download.

## Use the AppImage

It needs a 64-bit Intel or AMD computer from about 2013 or later, and a system such as
Ubuntu 24.04, Debian 13, Fedora 43, or newer. It is also tested on Arch and openSUSE Tumbleweed.

1. Download [Listenmark-0.2.0-x86_64.AppImage](https://github.com/retro-specced/listenmark/releases/download/v0.2.0/Listenmark-0.2.0-x86_64.AppImage) (54 MB).
2. Allow it to run: in your file manager, open its properties and tick the option to run it as a
   program. Or run `chmod +x Listenmark-*.AppImage`.
3. Open it. To transcribe, go to **Preferences → Transcription** and download a model.
   Listenmark suggests one for your computer.
4. Press **Test** on the same page. You want to see *Working: Whisper uses* and the name of your
   graphics card.

It uses your system's own graphics driver, so nothing extra is needed for AMD, Intel or NVIDIA if
Vulkan already works. Only an NVIDIA card (RTX 3060) has been tested. The very first transcription
takes a little longer while the driver prepares itself.

To get a menu entry and icon, use a tool such as [Gear Lever](https://flathub.org/apps/it.mijorus.gearlever).
The AppImage does not update itself. It contains its own copies of GTK, GStreamer and other
libraries, so download new versions when they come out to get their security fixes.

## Set it up on Fedora

There are two parts: the app itself, and [whisper.cpp](https://github.com/ggml-org/whisper.cpp),
which does the transcribing.

### 1. Install Listenmark

Install the package from the [releases page](https://github.com/retro-specced/listenmark/releases):

    sudo dnf install https://github.com/retro-specced/listenmark/releases/download/v0.2.0/listenmark-0.2.0-1.fc45.noarch.rpm

Listenmark is now in your app menu.

<details>
<summary>Or build the package yourself</summary>

    sudo dnf install git rpm-build dnf5-plugins
    git clone https://github.com/retro-specced/listenmark
    cd listenmark
    sudo dnf builddep packaging/listenmark.spec
    ./packaging/build-rpm.sh
    sudo dnf install ./dist/listenmark-*.noarch.rpm

</details>

### 2. Build whisper.cpp

Fedora's own `whisper-cpp` package has only the library, not the `whisper-cli` program
Listenmark runs, so you need to build it yourself. These steps build it with Vulkan, which
lets it use your graphics card. This takes a few minutes.

    sudo dnf install git cmake gcc-c++ glslc spirv-headers-devel vulkan-loader-devel
    git clone --depth 1 --branch v1.9.6 https://github.com/ggml-org/whisper.cpp ~/whisper.cpp
    cd ~/whisper.cpp
    cmake -B build -DGGML_VULKAN=ON -DCMAKE_BUILD_TYPE=Release
    cmake --build build -j$(nproc) --target whisper-cli

The graphics card also needs a working Vulkan driver. Fedora includes one for AMD and Intel.
For NVIDIA, install the [driver from RPM Fusion](https://rpmfusion.org/Howto/NVIDIA). So far
only an NVIDIA card (RTX 3060) has been tested. Without a usable card everything still
works, just much more slowly.

### 3. Let Listenmark find it

    mkdir -p ~/.local/bin
    ln -sf ~/whisper.cpp/build/bin/whisper-cli ~/.local/bin/whisper-cli

Keep the `~/whisper.cpp` folder: this is a link to the program inside it.

### 4. Download a model

Open Listenmark and go to **Preferences → Transcription**. Listenmark suggests a model for your
computer:

| Model | Download | Good for |
|---|---|---|
| Large | 1.6 GB | Best choice with a graphics card. Uses about 3 GB of its memory |
| Small | 490 MB | No graphics card, or one with less memory |
| Basic | 150 MB | Slower computers. English only, more mistakes |

As a guide, an RTX 3060 transcribes a 92-minute episode in about 3½ minutes with the large model.

### 5. Check that it works

1. Open Listenmark and go to **Preferences → Transcription**.
2. **whisper-cli** should show a path, and **Model** the one you downloaded.
3. Press **Test**. You want to see *Working: Whisper uses* and the name of your graphics card.

Then open an episode and press **Transcribe**.

### If something is wrong

| What you see | What to do |
|---|---|
| *whisper-cli was not found* | Repeat step 3, or use the folder button beside **whisper-cli** to choose `~/whisper.cpp/build/bin/whisper-cli`. |
| *Transcribing needs a Whisper model* | Repeat step 4. You can also put any `ggml-*.bin` model in `~/.local/share/listenmark/models`. |
| *Whisper is using the processor* | Run `sudo dnf install vulkan-tools`, then `vulkaninfo --summary`. If your card isn't listed, the driver is the problem. If it is, delete `~/whisper.cpp/build` and repeat step 2. |
| It uses the wrong whisper-cli | Listenmark uses the one chosen in Preferences, then the first on your `PATH`, then `~/.local/bin`. Choose the right one in Preferences. |

## Run it without installing

    git clone https://github.com/retro-specced/listenmark
    cd listenmark
    sudo dnf install dnf5-plugins
    sudo dnf builddep packaging/listenmark.spec
    sudo dnf install gstreamer1-plugins-good gstreamer1-plugin-libav libsoup3
    ./run

This builds into `_build` and `_install` inside this folder and starts the app. It uses the
same library as the installed app.

## Using the transcript

| Do this | To |
|---|---|
| Click a sentence | Select it |
| Ctrl+click / Shift+click | Add a sentence / extend the selection |
| Drag | Select exact words |
| Double-click, or click a time | Play from there |
| Enter, or Add Note | Write a note about the selection |
| Click highlighted text | Open its note |

## Where things are kept

Library, notes and downloads are in `~/.local/share/listenmark`; pictures are in
`~/.cache/listenmark`. Nothing is sent anywhere except requests to the podcasts
themselves, your search term to Apple's podcast directory when you search by name, and
Hugging Face when you download a model.

## Tests

    pytest                                              # logic
    tests/ui/run.sh python3 "$PWD/tests/ui/widgets.py"  # widgets, on a hidden display
    ./run --build-only && tests/ui/run.sh python3 "$PWD/tests/ui/app.py" AUDIO.mp3 SHOTS_FOLDER

## How word timing works

Whisper's DTW alignment marks roughly where each word *ends*. A word therefore runs
from the end of the previous one to its own end, and after a pause its start moves to
where the sound picks up again. See `transcription/parser.py`. **Preferences → Highlight
Timing** shifts the highlight without transcribing again.

## Credits

Made by Gerald Castillo, with [Claude](https://claude.com/claude-code) as co-author.

## Licence

Copyright © 2026 Gerald Castillo. Listenmark is free software: you can redistribute it
and/or modify it under the terms of the [GNU General Public License](LICENSE), version 3
or, at your option, any later version. It comes with no warranty.
