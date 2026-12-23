import os

from gi.repository import Adw, Gio, Gtk

from .. import RESOURCE
from ..core import background
from ..transcription import engine
from ..transcription.models import MODELS, recommended, size_text


class ModelRow(Adw.ActionRow):
    """One model to download."""

    def __init__(self, app, model):
        super().__init__(use_markup=False, subtitle_lines=2)
        self._app = app
        self.model = model
        self.set_title(f"{model.title} ({size_text(model.size)})")
        self.set_subtitle(model.about)
        self._bar = Gtk.ProgressBar(valign=Gtk.Align.CENTER, width_request=90)
        self._cancel = Gtk.Button(icon_name="process-stop-symbolic", tooltip_text="Cancel",
                                  valign=Gtk.Align.CENTER, css_classes=["flat", "circular"])
        self._cancel.connect("clicked", lambda _: app.models.cancel(model.name))
        self._get = Gtk.Button(label="Download", valign=Gtk.Align.CENTER)
        self._get.connect("clicked", lambda _: app.models.download(model))
        self._done = Gtk.Label(label="Installed", css_classes=["dimmed"])
        for widget in (self._bar, self._cancel, self._get, self._done):
            self.add_suffix(widget)

    def refresh(self, installed: bool):
        fraction = self._app.models.progress.get(self.model.name)
        busy = fraction is not None
        self._bar.set_visible(busy)
        self._cancel.set_visible(busy)
        self._get.set_visible(not busy and not installed)
        self._done.set_visible(not busy and installed)
        if busy:
            self.show_progress(fraction)

    def show_progress(self, fraction: float):
        self._bar.set_fraction(fraction)
        self._bar.set_tooltip_text(f"{fraction:.0%}")

    def recommend(self):
        self.set_subtitle(f"{self.model.about} Recommended for this computer.")
        self._get.add_css_class("suggested-action")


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
    download_group = Gtk.Template.Child()
    transcription_page = Gtk.Template.Child()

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
        self._rows = [ModelRow(app, model) for model in MODELS]
        for row in self._rows:
            self.download_group.add(row)
        self._handlers = [app.models.connect("changed", lambda _: self._show_whisper()),
                          app.models.connect("finished", lambda *_: self._show_whisper()),
                          app.models.connect("progress", self._on_progress)]
        self.connect("closed", lambda _: self._stop_listening())
        self._show_whisper()
        self._recommend()
        if app.queue.problem():
            self.set_visible_page(self.transcription_page)

    def _stop_listening(self):
        while self._handlers:
            self._app.models.disconnect(self._handlers.pop())

    def _on_progress(self, _store, name, fraction):
        for row in self._rows:
            if row.model.name == name:
                row.show_progress(fraction)

    def _recommend(self):
        whisper = self._app.queue.whisper()

        def done(gpu, error):
            best = recommended("" if error else gpu)
            for row in self._rows:
                if row.model.name == best:
                    row.recommend()
        if whisper:
            background.run(lambda: engine.find_gpu(whisper), done)

    def _show_whisper(self):
        path = self._app.queue.whisper()
        included = path and path == engine.bundled_whisper()
        self.whisper_row.set_subtitle("Included with Listenmark" if included else path or "Not found")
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
        installed = {engine.model_name(m) for m in self._models}
        for row in self._rows:
            row.refresh(row.model.name in installed)
        problem = self._app.queue.problem()
        self.device_button.set_sensitive(not problem)
        if problem and path:
            problem = "Download a model first."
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
