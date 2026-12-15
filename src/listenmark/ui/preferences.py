import os

from gi.repository import Adw, Gio, Gtk

from .. import RESOURCE
from ..core import background
from ..transcription import engine


@Gtk.Template(resource_path=f"{RESOURCE}/ui/preferences.ui")
class Preferences(Adw.PreferencesDialog):
    __gtype_name__ = "ListenmarkPreferences"
    skip_back = Gtk.Template.Child()
    skip_forward = Gtk.Template.Child()
    text_scale = Gtk.Template.Child()
    highlight_offset = Gtk.Template.Child()
    whisper_row = Gtk.Template.Child()
    whisper_choose = Gtk.Template.Child()
    whisper_reset = Gtk.Template.Child()
    model_row = Gtk.Template.Child()
    language_row = Gtk.Template.Child()
    device_row = Gtk.Template.Child()
    device_button = Gtk.Template.Child()
    device_spinner = Gtk.Template.Child()

    def __init__(self, app):
        super().__init__()
        self._app = app
        self._settings = settings = app.settings
        for key, row in (("skip-back", self.skip_back), ("skip-forward", self.skip_forward),
                         ("transcript-scale", self.text_scale), ("highlight-offset", self.highlight_offset)):
            settings.bind(key, row, "value", Gio.SettingsBindFlags.DEFAULT)
        self.whisper_choose.connect("clicked", lambda _: self._choose_whisper())
        self.whisper_reset.connect("clicked", lambda _: self._set_whisper(""))

        self._codes = ["feed", "auto"] + sorted(engine.LANGUAGES, key=engine.LANGUAGES.get)
        names = ["Same as Podcast", "Detect"] + [engine.LANGUAGES[c] for c in self._codes[2:]]
        self.language_row.set_model(Gtk.StringList.new(names))
        code = settings.get_string("whisper-language")
        self.language_row.set_selected(self._codes.index(code) if code in self._codes else 0)
        self.language_row.connect("notify::selected", lambda row, _: settings.set_string(
            "whisper-language", self._codes[row.get_selected()]))

        self._models: list[str] = []
        self._loading = False
        self.model_row.connect("notify::selected", self._on_model)
        self.device_button.connect("clicked", lambda _: self._test())
        self._show_whisper()

    def _show_whisper(self):
        path = self._app.queue.whisper()
        self.whisper_row.set_subtitle(path or "Not found")
        self.whisper_reset.set_visible(bool(self._settings.get_string("whisper-path")))
        self._loading = True
        self._models = self._app.queue.models()
        chosen = self._app.queue.model()
        if chosen and chosen not in self._models:
            self._models.append(chosen)
        self.model_row.set_model(Gtk.StringList.new(
            [engine.model_name(m) or os.path.basename(m) for m in self._models] or ["None found"]))
        self.model_row.set_selected(self._models.index(chosen) if chosen else 0)
        self.model_row.set_sensitive(bool(self._models))
        self._loading = False
        problem = self._app.queue.problem()
        self.device_button.set_sensitive(not problem)
        self.device_row.set_subtitle(problem or "Check whether Whisper can use it.")

    def _on_model(self, row, _):
        if not self._loading and self._models:
            self._settings.set_string("whisper-model", self._models[row.get_selected()])

    def _set_whisper(self, path: str):
        self._settings.set_string("whisper-path", path)
        self._show_whisper()

    def _choose_whisper(self):
        dialog = Gtk.FileDialog(title="Choose whisper-cli")

        def chosen(dialog, result):
            try:
                path = dialog.open_finish(result).get_path()
            except Exception:
                return  # dismissed
            if path and os.access(path, os.X_OK):
                self._set_whisper(path)
            else:
                self.add_toast(Adw.Toast(title="That file is not a program"))
        dialog.open(self._app.window, None, chosen)

    def _test(self):
        whisper, model = self._app.queue.whisper(), self._app.queue.model()
        self.device_button.set_sensitive(False)
        self.device_spinner.set_visible(True)
        self.device_row.set_subtitle("Testing…")

        def done(device, error):
            self.device_button.set_sensitive(True)
            self.device_spinner.set_visible(False)
            if error:
                self.device_row.set_subtitle(f"Whisper could not run: {error}")
            elif device.gpu:
                self.device_row.set_subtitle(f"Working: Whisper uses {device.name}")
            else:
                self.device_row.set_subtitle(
                    "Whisper is using the processor, which is much slower. "
                    "This whisper-cli may have been built without graphics support.")
        background.run(lambda: engine.test_device(whisper, model), done)
