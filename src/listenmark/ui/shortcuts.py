"""The list of keyboard shortcuts."""

from gi.repository import Adw, Gtk

SECTIONS = (
    ("Playback", (
        ("Play or pause", "<Control>space"),
        ("Skip back", "<Control>Left"),
        ("Skip forward", "<Control>Right"),
        ("Faster", "<Control>plus"),
        ("Slower", "<Control>minus"),
    )),
    ("Transcript", (
        ("Select sentence", "Up Down"),
        ("Extend selection", "<Shift>Up <Shift>Down"),
        ("Add note about selection", "Return"),
        ("Clear selection", "Escape"),
        ("Find in transcript", "<Control>f"),
    )),
    ("Notes", (
        ("New note at this moment", "<Control>n"),
        ("Bold", "<Control>b"),
        ("Italic", "<Control>i"),
        ("Underline", "<Control>u"),
        ("Strikethrough", "<Control><Shift>x"),
        ("Highlight", "<Control><Shift>h"),
        ("Undo", "<Control>z"),
        ("Redo", "<Control><Shift>z"),
    )),
    ("General", (
        ("Add podcast", "<Control>d"),
        ("Refresh all podcasts", "<Control>r"),
        ("Preferences", "<Control>comma"),
        ("Keyboard shortcuts", "<Control>question"),
        ("Quit", "<Control>q"),
    )),
)


def show(parent):
    if hasattr(Adw, "ShortcutsDialog"):
        dialog = Adw.ShortcutsDialog()
        for title, items in SECTIONS:
            section = Adw.ShortcutsSection(title=title)
            for name, keys in items:
                section.add(Adw.ShortcutsItem(title=name, accelerator=keys))
            dialog.add(section)
        dialog.present(parent)
        return
    # libadwaita before 1.8
    page = Gtk.ShortcutsSection(section_name="shortcuts", visible=True, max_height=12)
    for title, items in SECTIONS:
        group = Gtk.ShortcutsGroup(title=title)
        for name, keys in items:
            group.add_shortcut(Gtk.ShortcutsShortcut(title=name, accelerator=keys))
        page.add_group(group)
    window = Gtk.ShortcutsWindow(transient_for=parent, modal=True)
    window.add_section(page)
    window.present()
