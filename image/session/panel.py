"""The Boot launcher and the settings-only window opened from Home."""
import os
from pathlib import Path
import sys

import dbus
from dbus.mainloop.glib import DBusGMainLoop
import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango

sys.path.insert(0, str(Path(__file__).parent))
from console import APP, STATUS, PLAYER, DEVICES, HALT, RESTART
from devices import Outputs, restore, topology
from diagnostics import summary
from keypad import edit, move, rows
from navigation import Pads
from settings import Settings
from update_panel import UpdatePanel
from connections import Connections

ART = APP / "resources/presentation/Resources"
NIGHT = "#060a25"
ICE = "#73faff"
HINT = "↑ ↓   Move       Enter / A   Select       Esc / B   Back"


def label(text, name=""):
    view = Gtk.Label(label=text, xalign=0)
    view.set_name(name)
    view.set_line_wrap(True)
    view.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    view.set_max_width_chars(46)
    return view


class Panel(Settings, Connections, UpdatePanel):
    def __init__(self, page):
        self.page = page
        self.choice = None
        self.touched = False
        self.generation = 0
        self.entry = None
        self.wifi = self.blue = self.bus = None
        self.audio = Outputs()
        self.dev = (APP / "resources/host/pads/helper.json").is_file()
        self.mode = Path("/run/teleos-mode").read_text().strip()
        self.temporary = self.mode != "portable"
        self.window = Gtk.Window(title="TeleOS Boot")
        self.window.set_decorated(False)
        self.window.connect("delete-event", lambda *_: True)
        self.window.connect("key-press-event", self.key)
        self.window.fullscreen()
        self.screen = self.window.get_screen()
        self.css = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_screen(self.screen, self.css,
                                                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        overlay = Gtk.Overlay()
        self.window.add(overlay)
        overlay.add(Gtk.DrawingArea())
        self.background = Gtk.Image()
        overlay.add_overlay(self.background)
        shade = Gtk.EventBox()
        shade.set_name("shade")
        shade.connect("button-press-event", lambda *_: self.stop())
        overlay.add_overlay(shade)
        self.container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.container.set_valign(Gtk.Align.CENTER)
        self.container.set_halign(Gtk.Align.START)
        shade.add(self.container)
        self.monitors = topology()
        self.resize()
        self.screen.connect("size-changed", self.resize)
        self.pads = Pads(self.navigate, self.disconnected)
        if self.page == "settings":
            self.window.set_keep_above(True)
            self.settings()
        else:
            self.home()
        self.window.show_all()
        if self.page == "settings":
            self.window.present()
        GLib.timeout_add(40, self.pads.poll)
        GLib.timeout_add_seconds(2, self.hotplug)
        if not self.touched:
            self.remaining = 6
            GLib.timeout_add_seconds(1, self.countdown)

    def hotplug(self):
        current = topology()
        if current != self.monitors:
            self.monitors = current
            restore()
        return self.choice is None

    def resize(self, *_):
        width, height = self.screen.get_width(), self.screen.get_height()
        self.scale = max(.5, min(width / 1280, height / 720))
        size = self.px
        self.css.load_from_data(f"""
            * {{ font-family: "DejaVu Sans"; font-size: {size(19)}px; color: #e2eeff; }}
            window {{ background-color: {NIGHT}; }}
            #shade {{ background-image: linear-gradient(90deg,rgba(6,10,37,.99),rgba(6,10,37,.92) 48%,rgba(6,10,37,.06)); }}
            #heading {{ font-size: {size(40)}px; font-weight: bold; color: white; }}
            #version {{ font-size: {size(16)}px; color: {ICE}; font-weight: bold; }}
            #hint {{ font-size: {size(16)}px; color: #cce0ff; }}
            #summary {{ color: #cce0ff; }}
            button, entry {{ background-image: none; background-color: rgba(29,43,83,.96);
               border: {size(3)}px solid #495b87; border-radius: {size(14)}px;
               box-shadow: none; text-shadow: none; min-height: 0; min-width: 0;
               padding: {size(9)}px {size(18)}px; outline: none; }}
            entry {{ font-size: {size(23)}px; color: white; }}
            button label {{ font-weight: bold; font-size: {size(20)}px; color: white; }}
            #key {{ padding: {size(8)}px {size(6)}px; }}
            #key label {{ font-size: {size(18)}px; }}
            button:hover {{ border-color: white; }}
            button:focus {{ background-color: {ICE}; border-color: white; }}
            button:focus label {{ color: {NIGHT}; }}
        """.encode())
        pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(ART / "Twilight.png"), width, height, False)
        self.background.set_from_pixbuf(pixbuf)
        self.container.set_spacing(size(11))
        self.container.set_margin_start(size(80))
        if hasattr(self, "heading"):
            self.heading.set_size_request(size(550), -1)
            self.logo.set_from_pixbuf(self.mark())

    def px(self, value):
        return max(1, round(value * self.scale))

    def mark(self):
        return GdkPixbuf.Pixbuf.new_from_file_at_scale(str(ART / "Mark.png"), self.px(62), self.px(62), True)

    def countdown(self):
        if self.touched:
            return False
        self.remaining -= 1
        if self.remaining <= 0:
            self.finish(PLAYER)
            return False
        self.hint.set_text(f"Starting in {self.remaining} s    ·    Press Esc to stay")
        return True

    def stop(self):
        self.touched = True
        if not self.entry and self.choice is None:
            self.hint.set_text(HINT)

    def disconnected(self):
        self.touched = True
        self.hint.set_text("Controller lost. Reconnect it or use a keyboard.")

    def key(self, window, event):
        if self.choice is not None:
            return True
        self.stop()
        name = Gdk.keyval_name(event.keyval)
        if self.entry:
            if name in ("Return", "KP_Enter"):
                self.submit()
                return True
            if name in ("BackSpace", "Delete", "Left", "Right"):
                self.type_key(name)
                return True
            point = Gdk.keyval_to_unicode(event.keyval)
            if point and chr(point).isprintable() and not event.state & Gdk.ModifierType.CONTROL_MASK:
                self.type_key(chr(point))
                return True
        if name in ("Up", "Down", "Left", "Right", "Return", "KP_Enter", "space", "Escape"):
            self.navigate(name)
            return True
        return False

    def navigate(self, name):
        if self.choice is not None:
            return
        self.stop()
        focus = self.window.get_focus()
        if name in ("Up", "Down", "Left", "Right"):
            row, col = next(((r, line.index(focus)) for r, line in enumerate(self.grid)
                             if focus in line), (0, 0))
            if self.entry:
                row, col = move([len(line) for line in self.grid], row, col, name)
            else:
                row = (row + (1 if name in ("Down", "Right") else -1)) % len(self.grid)
            self.grid[row][col].grab_focus()
        elif name in ("Return", "KP_Enter", "space"):
            if any(focus in row for row in self.grid):
                focus.clicked()
        elif name == "Escape":
            self.select(self.back)

    def finish(self, code):
        if self.page == "settings" or self.choice is not None:
            return
        self.choice = code
        self.touched = True
        self.pads.close()
        self.cleanup()
        if self.bus:
            self.bus.close()
        if code in (PLAYER, DEVICES):
            self.show("Opening TeleOS", "Starting with " + ("gamepads and rumble." if code == DEVICES
                      else "keyboard and mouse."), [])
            self.hint.set_text("Ctrl + Enter   Home      Ctrl + Q   Quit")
        os.write(int(sys.argv[2]), bytes([code]))
        os.close(int(sys.argv[2]))
        if code in (HALT, RESTART):
            Gtk.main_quit()

    def select(self, callback):
        self.stop()
        try:
            return callback()
        except (dbus.DBusException, ValueError, OSError, KeyError):
            self.unavailable()

    def later(self, seconds, callback):
        current = self.generation

        def checked():
            if self.generation != current:
                return False
            return bool(self.select(callback))
        GLib.timeout_add(round(seconds * 1000), checked)

    def button(self, text, callback, key=False):
        item = Gtk.Button()
        content = label(text)
        content.set_line_wrap(False)
        content.set_ellipsize(Pango.EllipsizeMode.END)
        if key:
            content.set_xalign(.5)
            item.set_name("key")
        item.add(content)
        item.connect("clicked", lambda _: self.select(callback))
        return item

    def show(self, title, description, actions, back=None, focus=0):
        self.generation += 1
        self.back = back or self.home
        if self.entry:
            self.entry.set_text("")
            self.entry = None
            self.submit = None
        for child in self.container.get_children():
            child.destroy()
        brand = Gtk.Box(spacing=self.px(12))
        self.logo = Gtk.Image.new_from_pixbuf(self.mark())
        brand.add(self.logo)
        brand.add(label("TeleOS Boot    /    Developer Preview 1", "version"))
        self.container.add(brand)
        self.heading = label(title, "heading")
        self.heading.set_size_request(self.px(550), -1)
        self.container.add(self.heading)
        self.summary = label(description, "summary")
        self.container.add(self.summary)
        self.grid = []
        for text, callback in actions:
            item = self.button(text, callback)
            self.grid.append([item])
            self.container.add(item)
        self.hint = label("Starting in 6 s    ·    Press Esc to stay", "hint")
        self.container.pack_end(self.hint, False, False, 0)
        if self.touched or self.page != "welcome" or self.mode != "try":
            self.stop()
        self.container.show_all()
        if self.grid:
            self.grid[min(focus, len(self.grid) - 1)][0].grab_focus()

    def listing(self, title, detail, choices, back, page=0):
        part = choices[page * 4:page * 4 + 4]
        if len(choices) > 4:
            pages = (len(choices) + 3) // 4
            detail += f"    {page + 1} / {pages}"
            part.append(("Next page", lambda: self.listing(title, detail.rsplit("    ", 1)[0],
                         choices, back, (page + 1) % pages)))
        self.show(title, detail, part + [("Go back", back)], back)

    def home(self):
        if self.page == "settings":
            self.pads.close()
            self.cleanup()
            if self.bus:
                self.bus.close()
            self.choice = 0
            Gtk.main_quit()
            return
        if self.page == "welcome" and self.mode.startswith("refused"):
            reason = {
                "missing": "The selected volume is missing.",
                "ambiguous": "The volume identity is ambiguous.",
                "readonly": "This volume is read-only.",
                "unclean": "The last session did not close cleanly.",
                "space": "There is too little free space.",
                "version": "This volume needs a different preview.",
                "copy": "Use build 6 or upgrade a copy of this volume.",
                "identity": "The volume identity does not match.",
                "binding": "The original library is unavailable.",
                "layout": "The data layout is not recognized.",
            }.get(self.mode.removeprefix("refused-"), "The volume could not be verified.")
            self.show("Data unavailable", reason + "\nContinue with temporary data or turn off.",
                      [("Power", self.power), ("Continue in Try TeleOS", self.try_mode)])
            return
        title, detail = {
            "welcome": ("Ready to play", "Play offline with a keyboard and mouse.\nProgress clears when you turn off this session."),
            "return": ("Back at Boot", "The console has closed. Open it again or turn off this session."),
            "recovery": ("Console stopped", "Check your last save after reopening. Session details can help you find the problem."),
            "denied": ("Power unavailable", "The system declined the request. Your session is still open."),
        }[self.page]
        play = "Retry with keyboard" if self.page == "recovery" else "Open with keyboard"
        if self.page == "welcome":
            play = "Try TeleOS" if self.temporary else "Play with keyboard"
            if not self.temporary:
                title = "Portable TeleOS"
                detail = "Experimental • Your library and progress stay on the selected test volume. It is not encrypted."
        if self.page == "return" and self.temporary:
            detail = "Progress is temporary. Reopen TeleOS or turn off this session."
        actions = [(play, lambda: self.finish(PLAYER))]
        if self.dev:
            actions.append(("Play with gamepads", self.consent))
        actions.extend([("System settings", self.settings), ("Session details", self.details), ("Power", self.power)])
        self.show(title, detail, actions)

    def try_mode(self):
        self.mode = "try"
        self.home()

    def consent(self):
        self.show("Allow gamepads?", "TeleOS can read supported controllers and request rumble until you close the console.",
                  [("Go back", self.home), ("Allow gamepads and rumble", lambda: self.finish(DEVICES))])

    def details(self):
        self.show("Session details", summary(self.mode, STATUS), [("Go back", self.home)])

    def power(self):
        message = ("Turning off or restarting clears this temporary session." if self.temporary else
                   "Keep the test volume connected until shutdown finishes.")
        self.show("Power", message, [("Go back", self.home), ("Shut down", lambda: self.confirm(HALT)),
                  ("Restart", lambda: self.confirm(RESTART))])

    def confirm(self, code):
        action = "Shut down" if code == HALT else "Restart"
        message = ("This session will end. Temporary progress will be lost." if self.temporary else
                   "TeleOS will finish writing your portable data before turning off.")
        self.show(action + " now?", message, [("Cancel", self.power), (action, lambda: self.finish(code))], self.power)

    def type_key(self, key):
        value, cursor = edit(self.entry.get_text(), self.entry.get_position(), key)
        self.entry.set_text(value)
        self.entry.set_position(cursor)

    def keyboard(self, title, message, submit, cancel):
        self.show(title, message, [], cancel)
        self.entry = Gtk.Entry()
        self.entry.set_visibility(False)
        self.entry.set_input_purpose(Gtk.InputPurpose.PASSWORD)
        self.entry.set_can_focus(False)
        self.entry.set_max_length(64)
        self.entry.set_width_chars(32)
        self.entry.set_sensitive(False)
        self.container.add(self.entry)
        self.submit = lambda: self.select(lambda: submit(self.entry.get_text()))
        self.hint.set_text("Type and press Enter, or choose keys with the D-pad and A.")
        self.keys = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=self.px(6))
        self.keys.set_size_request(self.px(670), -1)
        self.container.add(self.keys)
        self.layout(0)

    def layout(self, layer):
        self.grid = []
        for child in self.keys.get_children():
            child.destroy()
        items = [[(letter, lambda c=letter: self.type_key(c)) for letter in row] for row in rows(layer)]
        items += [[("ABC" if layer != 1 else "abc", lambda: self.layout(1 if layer != 1 else 0)),
                   ("#+=" if layer != 2 else "abc", lambda: self.layout(2 if layer != 2 else 0)),
                   ("Space", lambda: self.type_key(" ")), ("Delete", lambda: self.type_key("BackSpace"))],
                  [("Cancel", self.back), ("Connect", self.submit)]]
        for keys in items:
            line = Gtk.Box(homogeneous=True, spacing=self.px(6))
            buttons = [self.button(text, callback, key=True) for text, callback in keys]
            for item in buttons:
                line.pack_start(item, True, True, 0)
            self.keys.add(line)
            self.grid.append(buttons)
        self.container.show_all()
        self.grid[0][0].grab_focus()


if __name__ == "__main__":
    DBusGMainLoop(set_as_default=True)
    Gtk.Settings.get_default().set_property("gtk-entry-password-hint-timeout", 0)
    panel = Panel(sys.argv[1])
    Gtk.main()
    sys.exit(panel.choice)
