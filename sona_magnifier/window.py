"""The settings window. Every control has a label a screen reader reads,
and an underlined letter (Alt+letter) to reach it."""

from gi.repository import Gdk, GdkX11, Gtk

from . import filters, hotkeys, pointer
from .settings import ZOOM_MAX, ZOOM_MIN, zoom_words

CSS = b"""
#sona-magnifier-settings, #sona-magnifier-settings * { font-size: 15pt; }
#sona-magnifier-settings .status { font-weight: bold; }
"""


class SettingsWindow(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Sona Magnifier")
        self.app = app
        self.s = app.settings
        self.updating = False
        self.refreshers = []
        self.set_name("sona-magnifier-settings")
        self.set_default_size(820, 640)
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_border_width(14)
        self.add(box)

        self.status = Gtk.Label(xalign=0)
        self.status.set_line_wrap(True)
        self.status.get_style_context().add_class("status")
        box.pack_start(self.status, False, False, 0)

        self.on_switch = Gtk.CheckButton.new_with_mnemonic(
            "_Magnifier on (Super+Alt+M)")
        self.on_switch.connect("toggled", self._on_toggled)
        box.pack_start(self.on_switch, False, False, 0)

        notebook = Gtk.Notebook()
        box.pack_start(notebook, True, True, 0)
        notebook.append_page(self._zoom_page(), Gtk.Label(label="Zoom and view"))
        notebook.append_page(self._colors_page(), Gtk.Label(label="Colors"))
        notebook.append_page(self._pointer_page(), Gtk.Label(label="Pointer"))
        notebook.append_page(self._follow_page(), Gtk.Label(label="Following"))
        notebook.append_page(self._speech_page(), Gtk.Label(label="Reading aloud"))
        notebook.append_page(self._keys_page(), Gtk.Label(label="Keys and start"))

        buttons = Gtk.Box(spacing=10)
        close = Gtk.Button.new_with_mnemonic("_Close window")
        close.set_tooltip_text("The magnifier and its keys keep working")
        close.connect("clicked", lambda b: self.destroy())
        quit_ = Gtk.Button.new_with_mnemonic("_Quit Sona Magnifier")
        quit_.connect("clicked", lambda b: app.quit_all())
        buttons.pack_end(quit_, False, False, 0)
        buttons.pack_end(close, False, False, 0)
        box.pack_start(buttons, False, False, 0)

        self.connect("key-press-event", self._key)
        self.s.listeners.append(self._setting_changed)
        self.connect("destroy", lambda w: self.s.listeners.remove(self._setting_changed))
        self.refresh()
        self.show_all()

    def present_now(self):
        self.show_all()
        gw = self.get_window()
        if gw is not None and isinstance(gw, GdkX11.X11Window):
            # A window opened from the background needs the X server's time,
            # or it opens behind the others and is not read.
            self.present_with_time(GdkX11.x11_get_server_time(gw))
        else:
            self.present()

    def _key(self, widget, event):
        if event.keyval == Gdk.KEY_Escape:
            self.destroy()
            return True
        return False

    # ----- building blocks -----

    def _grid(self):
        grid = Gtk.Grid(column_spacing=14, row_spacing=12)
        grid.set_border_width(14)
        grid.row = 0
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.add(grid)
        return grid, scroller

    def _row(self, grid, label_text, widget):
        label = Gtk.Label.new_with_mnemonic(label_text)
        label.set_xalign(0)
        label.set_mnemonic_widget(widget)
        # The label is the control's name, so a screen reader says it.
        widget.get_accessible().set_name(label.get_text())
        grid.attach(label, 0, grid.row, 1, 1)
        widget.set_hexpand(True)
        grid.attach(widget, 1, grid.row, 1, 1)
        grid.row += 1

    def _note(self, grid, text):
        label = Gtk.Label(label=text, xalign=0)
        label.set_line_wrap(True)
        label.set_max_width_chars(60)
        grid.attach(label, 0, grid.row, 2, 1)
        grid.row += 1
        return label

    def _check(self, grid, text, key):
        b = Gtk.CheckButton.new_with_mnemonic(text)

        def toggled(w):
            if not self.updating:
                self.s.set(key, w.get_active())
        b.connect("toggled", toggled)
        self.refreshers.append(lambda: b.set_active(bool(self.s[key])))
        grid.attach(b, 0, grid.row, 2, 1)
        grid.row += 1
        return b

    def _combo(self, grid, text, key, options, after=None):
        combo = Gtk.ComboBoxText()
        for oid, name in options:
            combo.append(oid, name)

        def changed(w):
            if not self.updating and w.get_active_id() is not None:
                self.s.set(key, w.get_active_id())
                if after:
                    after()
        combo.connect("changed", changed)
        self.refreshers.append(lambda: combo.set_active_id(str(self.s[key])))
        self._row(grid, text, combo)
        return combo

    def _spin(self, grid, text, key, lo, hi, step, digits=0, cast=int):
        adj = Gtk.Adjustment(value=self.s[key], lower=lo, upper=hi,
                             step_increment=step, page_increment=step * 4)
        spin = Gtk.SpinButton(adjustment=adj, digits=digits)

        def changed(w):
            if not self.updating:
                self.s.set(key, cast(round(w.get_value(), 2)))
        spin.connect("value-changed", changed)
        self.refreshers.append(lambda: spin.set_value(self.s[key]))
        self._row(grid, text, spin)
        return spin

    def _scale(self, grid, text, key, lo, hi, step):
        adj = Gtk.Adjustment(value=self.s[key], lower=lo, upper=hi,
                             step_increment=step, page_increment=step * 5)
        scale = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL, adjustment=adj)
        scale.set_digits(0)
        scale.set_value_pos(Gtk.PositionType.RIGHT)

        def changed(w):
            if not self.updating:
                self.s.set(key, int(round(w.get_value())))
        scale.connect("value-changed", changed)
        self.refreshers.append(lambda: scale.set_value(self.s[key]))
        self._row(grid, text, scale)
        return scale

    # ----- the pages -----

    def _zoom_page(self):
        grid, page = self._grid()
        self._combo(grid, "_View", "mode",
                    [("fullscreen", "Full screen"), ("lens", "Lens that follows the pointer")],
                    after=self.app._colors_need_view)
        self.zoom_spin = self._spin(grid, "_Zoom level (times)", "zoom",
                                    ZOOM_MIN, ZOOM_MAX, self.s["zoom_step"], 2, float)
        self._zoom_step(grid)
        self._spin(grid, "Lens _width (pixels)", "lens_width", 120, 7680, 20)
        self._spin(grid, "Lens _height (pixels)", "lens_height", 80, 4320, 20)
        self._combo(grid, "Full screen _tracking", "tracking", TRACKING_OPTIONS)
        self._check(grid, "_Smooth the edges of magnified text", "smooth")
        self._check(grid, "Show the _pointer in the magnifier", "show_pointer")
        self._spin(grid, "Most _updates per second", "frame_rate", 5, 240, 5)
        self._note(grid, "Full screen magnifies the whole screen. The lens is a "
                   "magnifying glass around the pointer. Super+Alt+V switches "
                   "between them. Super+Alt+Left and Right Bracket change the "
                   "lens size. The magnifier only updates when something moves "
                   "or changes. More updates per second look smoother. Fewer "
                   "keep the computer cooler.")
        return page

    def _zoom_step(self, grid):
        combo = Gtk.ComboBoxText()
        steps = [0.25, 0.5, 1.0, 2.0]
        for st in steps:
            combo.append(str(st), ("%g" % st))

        def changed(w):
            if not self.updating and w.get_active_id():
                v = float(w.get_active_id())
                self.s.set("zoom_step", v)
                self.zoom_spin.get_adjustment().set_step_increment(v)
        combo.connect("changed", changed)
        self.refreshers.append(lambda: combo.set_active_id(str(float(self.s["zoom_step"]))))
        self._row(grid, "Zoom _step for Super+Alt+Plus and Minus", combo)
        return combo

    def _colors_page(self):
        grid, page = self._grid()
        self._check(grid, "_Invert colors (Super+Alt+I)", "invert")
        self._combo(grid, "Color _scheme (Super+Alt+C for the next)", "color_scheme",
                    [(i, n) for i, n in filters.SCHEME_NAMES.items()],
                    after=self.app._colors_need_view)
        self._scale(grid, "_Contrast", "contrast", 0, 100, 5)
        self._scale(grid, "_Brightness", "brightness", -50, 50, 5)
        self._note(grid, "Colors show while the magnifier is on. In full screen "
                   "at zoom 1 they change the whole screen without magnifying it. "
                   "The high contrast schemes turn dark text and light pages into "
                   "the two colors named; turn on Invert if a page comes out the "
                   "wrong way round.")
        return page

    def _pointer_page(self):
        grid, page = self._grid()
        self._combo(grid, "_Pointer style (Super+Alt+P for the next)", "pointer_style",
                    pointer.STYLES)
        self._spin(grid, "Pointer si_ze, times bigger (Super+Alt+Period and Comma)",
                   "pointer_size", pointer.SIZE_MIN, pointer.SIZE_MAX, 0.5, 1, float)
        colors = [(c, pointer.COLOR_NAMES[c]) for c in pointer.COLOR_IDS]
        self._combo(grid, "Pointer _color, for the one color style", "pointer_color", colors)
        self._combo(grid, "_Outline color", "pointer_outline_color", colors)
        self._spin(grid, "Outline _thickness (0 for none)", "pointer_outline_width", 0, 12, 1)
        self._note(grid, "The pointer keeps the shape the program gives it: the "
                   "arrow, the text cursor, the hand on a link. The inverting "
                   "pointer shows the opposite colors of whatever is under it, "
                   "such as text. The opposite of the background pointer is black "
                   "on light places and white on dark ones. Your pointer works "
                   "with the magnifier on or off, and comes back after you log "
                   "in. Only Quit Sona Magnifier puts the normal pointer back "
                   "until the next log in.")
        return page

    def _follow_page(self):
        grid, page = self._grid()
        self._check(grid, "Follow the _mouse pointer", "follow_mouse")
        self._check(grid, "Follow the _keyboard focus", "follow_focus")
        self._check(grid, "Follow the _text cursor while typing", "follow_caret")
        self._check(grid, "Draw a _box around the keyboard focus", "focus_box")
        self._note(grid, "Following the keyboard uses the accessibility bus, as "
                   "screen readers do. It works with or without a screen reader.")
        return page

    def _speech_page(self):
        grid, page = self._grid()
        self._check(grid, "Read text _aloud as soon as I highlight it",
                    "auto_speak_selection")
        self._check(grid, "If nothing is highlighted, read the _copied text",
                    "speak_clipboard_fallback")
        self._check(grid, "_Say magnifier changes aloud (zoom level, colors)",
                    "speak_changes")

        modules = self.app.speaker.modules()
        self.module_combo = Gtk.ComboBoxText()
        self.module_combo.append("", "Speech Dispatcher's default")
        for mod in modules:
            self.module_combo.append(mod, mod)
        self.module_combo.connect("changed", self._module_changed)
        self.refreshers.append(lambda: self.module_combo.set_active_id(self.s["speech_module"]))
        self._row(grid, "Voice _engine", self.module_combo)

        self.voice_combo = Gtk.ComboBoxText()
        self.voice_combo.connect("changed", self._voice_changed)
        self._row(grid, "_Voice", self.voice_combo)
        self._fill_voices()

        self._scale(grid, "_Rate", "speech_rate", -100, 100, 5)
        self._scale(grid, "_Pitch", "speech_pitch", -100, 100, 5)
        self._scale(grid, "V_olume", "speech_volume", -100, 100, 5)

        buttons = Gtk.Box(spacing=10)
        test = Gtk.Button.new_with_mnemonic("_Test voice")
        test.connect("clicked", lambda b: self.app.speaker.say(
            "This is the voice Sona Magnifier reads with."))
        read = Gtk.Button.new_with_mnemonic("Read _highlighted text now")
        read.connect("clicked", lambda b: self.app.speak_selection(say_if_empty=True))
        stop = Gtk.Button.new_with_mnemonic("Sto_p reading")
        stop.connect("clicked", lambda b: self.app.speaker.stop())
        for b in (test, read, stop):
            buttons.pack_start(b, False, False, 0)
        grid.attach(buttons, 0, grid.row, 2, 1)
        grid.row += 1
        if not modules:
            self._note(grid, "Speech Dispatcher did not answer, so the voices "
                       "cannot be listed. %s" % (self.app.speaker.error or ""))
        self._note(grid, "Reading aloud uses Speech Dispatcher's voices on its "
                   "own. It works without a screen reader. Super+Alt+S reads "
                   "the highlighted text; press it again to stop.")
        return page

    def _module_changed(self, combo):
        if self.updating:
            return
        self.s.set("speech_module", combo.get_active_id() or "")
        self.s.set("speech_voice", "")
        self._fill_voices()

    def _fill_voices(self):
        self.updating = True
        try:
            self.voice_combo.remove_all()
            self.voice_combo.append("", "The engine's default voice")
            seen = set()
            for v in self.app.speaker.voices(self.s["speech_module"] or None):
                name, lang = v[0], v[1] if len(v) > 1 else ""
                if name in seen:
                    continue
                seen.add(name)
                self.voice_combo.append(name, "%s (%s)" % (name, lang) if lang else name)
            self.voice_combo.set_active_id(self.s["speech_voice"])
        finally:
            self.updating = False

    def _voice_changed(self, combo):
        if not self.updating and combo.get_active_id() is not None:
            self.s.set("speech_voice", combo.get_active_id())

    def _keys_page(self):
        grid, page = self._grid()
        from .app import desktop_owns_keys
        if desktop_owns_keys():
            self._note(grid, "On Sona's desktop these keys belong to the desktop: they "
                             "work in every program, also before Sona Magnifier has "
                             "started. Sona Manager's Keyboard Shortcuts page lists them.")
        else:
            self._check(grid, "Use Sona Magnifier's _keys", "hotkeys")
        self._check(grid, "Turn the magnifier on when I _log in", "start_at_login")
        self._note(grid, "A pointer you chose on the Pointer page comes back "
                   "after you log in by itself, even when the magnifier does "
                   "not start.")
        view = Gtk.TextView()
        view.set_editable(False)
        view.set_cursor_visible(True)
        view.set_wrap_mode(Gtk.WrapMode.WORD)
        view.get_buffer().set_text("\n".join(k[2] for k in hotkeys.KEYS))
        self._row(grid, "The keys, one on a line:", view)
        self.keys_note = self._note(grid, "")
        return page

    # ----- showing the current state -----

    def refresh(self):
        self.updating = True
        try:
            for r in self.refreshers:
                r()
            m = self.app.magnifier
            self.on_switch.set_active(m.active)
            if m.active:
                view = "lens" if self.s["mode"] == "lens" else "full screen"
                text = "The magnifier is on: %s, zoom %s." % (view, zoom_words(self.s["zoom"]))
            elif m.error:
                text = "The magnifier could not start: %s" % m.error
            else:
                text = "The magnifier is off."
            self.status.set_text(text)
            failed = self.app.keys.failed
            self.keys_note.set_text(
                "These keys are taken by another program and do not work: %s"
                % ", ".join(failed) if failed else "")
        finally:
            self.updating = False

    def _setting_changed(self, key, value):
        if not self.updating:
            self.refresh()

    def _on_toggled(self, button):
        if self.updating:
            return
        if button.get_active():
            self.app.turn_on()
        else:
            self.app.turn_off()


TRACKING_OPTIONS = [
    ("center", "Keep the pointer in the middle"),
    ("edge", "Move when the pointer reaches an edge"),
    ("proportional", "Move with the pointer, in proportion"),
]
