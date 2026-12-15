"""Find a podcast by name, or add one by its feed address."""

from gi.repository import Adw, Gio, GLib, Gtk

from ..core import feeds
from .widgets import artwork, clear


class AddPodcastDialog(Adw.Dialog):
    def __init__(self, app):
        super().__init__(title="Find Podcasts", content_width=520, content_height=600)
        self._app = app
        self._timer = 0
        self._cancel: Gio.Cancellable | None = None
        self.entry = Gtk.SearchEntry(placeholder_text="Podcast name or feed address", hexpand=True)
        self.entry.connect("search-changed", self._on_typed)
        self.entry.connect("activate", lambda _: self._go())
        self._list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"],
                                 valign=Gtk.Align.START, margin_top=12, margin_bottom=24,
                                 margin_start=12, margin_end=12)
        self._message = Adw.StatusPage()
        self._stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self._busy = Adw.Spinner(width_request=32, height_request=32, halign=Gtk.Align.CENTER,
                                 valign=Gtk.Align.CENTER)
        self._results = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, child=self._list)
        for child in (self._message, self._busy, self._results):
            self._stack.add_child(child)
        view = Adw.ToolbarView(content=self._stack)
        view.add_top_bar(Adw.HeaderBar())
        view.add_top_bar(Adw.Clamp(child=self.entry, margin_start=12, margin_end=12, margin_bottom=6))
        self.set_child(view)
        self.set_focus(self.entry)
        self.connect("closed", lambda _: self._stop())
        self._say("edit-find-symbolic", "Find Podcasts",
                  "Searches use Apple's podcast directory. Only what you type here is sent.")

    def _say(self, icon, title, description=""):
        self._message.set_icon_name(icon)
        self._message.set_title(GLib.markup_escape_text(title))
        self._message.set_description(GLib.markup_escape_text(description))
        self._stack.set_visible_child(self._message)

    def _stop(self):
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        if self._cancel:
            self._cancel.cancel()
            self._cancel = None

    def _on_typed(self, _entry):
        self._stop()
        # A feed address waits for Enter, so half-typed ones are not fetched.
        term = self.entry.get_text().strip()
        if len(term) >= 2 and not feeds.normalize_url(term):
            self._timer = GLib.timeout_add(350, self._on_timer)

    def _on_timer(self):
        self._timer = 0
        self._search()
        return GLib.SOURCE_REMOVE

    def _go(self):
        self._stop()
        url = feeds.normalize_url(self.entry.get_text())
        if url:
            self._stack.set_visible_child(self._busy)
            self._subscribe(url)
        elif self.entry.get_text().strip():
            self._search()

    def _subscribe(self, url, button=None):
        def done(podcast_id, error):
            if error:
                if button:
                    button.set_sensitive(True)
                    self._app.window.toast(error)
                else:
                    self._say("dialog-error-symbolic", "Podcast Not Added", error)
            elif button:
                button.set_label("Added")
            else:
                self.close()
                self._app.window.show_podcast(podcast_id)
        self._app.library.subscribe(url, done)

    def _search(self):
        self._stack.set_visible_child(self._busy)
        self._cancel = Gio.Cancellable()
        self._app.library.http.get(feeds.search_url(self.entry.get_text().strip()),
                                   self._found, cancellable=self._cancel)

    def _found(self, _status, body, _headers, error):
        if error:
            return self._say("network-offline-symbolic", "Search Unavailable", str(error))
        try:
            results = feeds.parse_search(body)
        except ValueError:
            return self._say("dialog-error-symbolic", "Search Unavailable", "The directory sent an unreadable answer.")
        clear(self._list)
        for result in results:
            # The text goes in afterwards, or "&" in a name would be read as markup.
            row = Adw.ActionRow(use_markup=False, title_lines=2, subtitle_lines=1)
            row.set_title(result["title"])
            row.set_subtitle(result["author"])
            row.add_prefix(artwork(self._app, result["artwork_url"], 48))
            known = self._app.library.db.podcast_by_url(result["feed_url"]) is not None
            button = Gtk.Button(label="Added" if known else "Add", sensitive=not known,
                                valign=Gtk.Align.CENTER)
            button.connect("clicked", self._on_add, result["feed_url"])
            row.add_suffix(button)
            self._list.append(row)
        if results:
            self._stack.set_visible_child(self._results)
        else:
            self._say("edit-find-symbolic", "No Results", "Try another name, or paste the feed address.")

    def _on_add(self, button, url):
        button.set_sensitive(False)
        self._subscribe(url, button)
