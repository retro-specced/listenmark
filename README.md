# Listenmark

A podcast app for GNOME/GTK that transcribes episodes on your own computer,
highlights each word as it is spoken, and turns any part of the transcript into
a formatted, tagged note.

## Run it

    ./run

This builds into `_build` and `_install` inside this folder and starts the app.
Nothing is installed on the system. To install it for your user instead:

    meson setup _user --prefix="$HOME/.local" && meson install -C _user

On Fedora it needs: `meson blueprint-compiler gtk4-devel libadwaita-devel
python3-gobject python3-feedparser libsoup3 gstreamer1-plugins-good ffmpeg`.

## Transcription

Listenmark runs `whisper-cli` from [whisper.cpp](https://github.com/ggml-org/whisper.cpp),
found on `PATH` or chosen in Preferences, with any `ggml-*.bin` model from the
`models` folder beside it or from `~/.local/share/listenmark/models`. Build it with
`-DGGML_VULKAN=ON` (needs `glslc` and `spirv-headers-devel`) or CUDA to use the
graphics card. **Preferences → Transcription → Test** shows which device is used.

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
