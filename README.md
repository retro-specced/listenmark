# Listenmark

A podcast app for GNOME/GTK that transcribes episodes on your own computer,
highlights each word as it is spoken, and turns any part of the transcript into
a formatted, tagged note.

![A transcript following the audio, with the current word lit up](docs/transcript.png)

![A note made from two parts of the transcript, in dark mode](docs/note.png)

## Set it up on Fedora

Listenmark is made for and tested on Fedora 45. There are two parts: the app itself, and
[whisper.cpp](https://github.com/ggml-org/whisper.cpp), which does the transcribing.
Without whisper.cpp you can still subscribe, play and download.

### 1. Install Listenmark

Install the package from the [releases page](https://github.com/retro-specced/listenmark/releases):

    sudo dnf install https://github.com/retro-specced/listenmark/releases/download/v0.1.1/listenmark-0.1.1-1.fc45.noarch.rpm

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

### 3. Download a model

Still in `~/whisper.cpp`:

    sh ./models/download-ggml-model.sh large-v3-turbo

| Model | Download | Good for |
|---|---|---|
| `large-v3-turbo` | 1.6 GB | Best choice with a graphics card. Uses about 3 GB of its memory |
| `small` | 490 MB | Less graphics memory, or a fast processor |
| `base.en` | 150 MB | Slower computers. English only, more mistakes |

As a guide, an RTX 3060 transcribes a 92-minute episode in about 3½ minutes with
`large-v3-turbo`.

### 4. Let Listenmark find it

    mkdir -p ~/.local/bin
    ln -sf ~/whisper.cpp/build/bin/whisper-cli ~/.local/bin/whisper-cli

Keep the `~/whisper.cpp` folder: this is a link to the program inside it.

### 5. Check that it works

1. Open Listenmark and go to **Preferences → Transcription**.
2. **whisper-cli** should show a path, and **Model** the one you downloaded.
3. Press **Test**. You want to see *Working: Whisper uses* and the name of your graphics card.

Then open an episode and press **Transcribe**.

### If something is wrong

| What you see | What to do |
|---|---|
| *whisper-cli was not found* | Repeat step 4, or use the folder button beside **whisper-cli** to choose `~/whisper.cpp/build/bin/whisper-cli`. |
| *No Whisper model was found* | Repeat step 3, or put any `ggml-*.bin` model in `~/.local/share/listenmark/models`. Then reopen Preferences. |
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
themselves and, when you search by name, your search term to Apple's podcast directory.

## Tests

    pytest                                              # logic
    tests/ui/run.sh python3 "$PWD/tests/ui/widgets.py"  # widgets, on a hidden display
    ./run --build-only && tests/ui/run.sh python3 "$PWD/tests/ui/app.py" AUDIO.mp3 SHOTS_FOLDER

## How word timing works

Whisper's DTW alignment marks roughly where each word *ends*. A word therefore runs
from the end of the previous one to its own end, and after a pause its start moves to
where the sound picks up again. See `transcription/parser.py`. **Preferences → Highlight
Timing** shifts the highlight without transcribing again.

## Licence

Copyright © 2026 Gerald Castillo. Listenmark is free software: you can redistribute it
and/or modify it under the terms of the [GNU General Public License](LICENSE), version 3
or, at your option, any later version. It comes with no warranty.
