"""System settings are independent of Universal's controller and game menus."""
import math
import time

from devices import apply, caption, connected, restore


class Settings:
    def settings(self):
        self.cleanup()
        self.show("System settings", "You can play offline without setup. Device settings last for this session.",
                  [("Network", self.network), ("Bluetooth", self.bluetooth),
                   ("Display", self.display), ("Sound", self.sound),
                   ("TeleOS updates", self.console_updates),
                   ("Return to TeleOS" if self.page == "settings" else "Go back", self.home)])

    def unavailable(self):
        self.cleanup()
        self.show("Setup unavailable", "The system could not finish that request. Check the device or "
                  "radio switch, then try again. You can still play offline.",
                  [("System settings", self.settings),
                   ("Return to TeleOS" if self.page == "settings" else "Return to Boot", self.home)], self.settings)

    def display(self):
        outputs = connected()
        detail = "Choose a display to review its supported sizes." if outputs else "No active display was reported."
        actions = [(caption(d.name) + "    " + (d.current or "Inactive"), lambda d=d: self.modes(d))
                   for d in outputs if d.current and d.modes]
        self.listing("Display", detail, actions + [("Check again", self.refresh_display)], self.settings)

    def refresh_display(self):
        restore()
        self.display()

    def modes(self, screen):
        order = {"1920x1080": 0, "1280x720": 1}
        choices = [(name, lambda name=name: self.preview(screen, name))
                   for name in sorted(screen.modes, key=lambda m: order.get(m, 2)) if name != screen.current]
        self.listing("Screen size", f"Now {screen.current}. Changes revert in 15 seconds unless kept.",
                     choices, self.display)

    def preview(self, screen, size):
        if screen.current not in screen.modes or not apply(screen.name, size):
            self.unavailable()
            return
        until = time.monotonic() + 15

        def undo():
            if not apply(screen.name, screen.current):
                restore()
            self.display()

        def countdown():
            seconds = math.ceil(until - time.monotonic())
            if seconds <= 0:
                undo()
                return False
            self.summary.set_text(f"{size}    •    Returning to {screen.current} in {seconds} s")
            return True

        self.show("Keep this size?", f"{size}    •    Returning to {screen.current} in 15 s",
                  [("Revert now", undo), ("Keep size", self.display)], undo)
        self.later(.5, countdown)

    def sound(self, focus=0):
        current = self.audio.current()
        mic = "Input available" if self.audio.has_input() else "No audio input"
        detail = "No audio output found."
        actions = []
        if current:
            muted = current.get("mute", False)
            volume = self.audio.volume(current)
            detail = caption(current.get("description", "Output")) + "\n"
            detail += f"{volume}%   •   " + ("Muted" if muted else "Sound on")
            actions = [("Unmute" if muted else "Mute", lambda: self.change("mute", 0)),
                       ("Volume up", lambda: self.change(5, 1)),
                       ("Volume down", lambda: self.change(-5, 2))]
        actions.extend([("Choose output", self.outputs), ("Check again", self.sound),
                        ("Go back", self.settings)])
        self.show("Sound", detail + "   •   " + mic + "\nNo microphone is open in Boot.",
                  actions, self.settings, focus)

    def change(self, action, index):
        if self.audio.adjust(action):
            self.sound(index)
        else:
            self.unavailable()

    def outputs(self):
        choices = [(caption(row.get("description", "Output")), lambda name=row["name"]: self.output(name))
                   for row in self.audio.sinks()]
        choices += [(name, lambda card=card, profile=profile: self.route(card, profile))
                    for card, profile, name in self.audio.hdmi_profiles()]
        detail = "Choose an output for this session." if choices else "Connect your TV, speakers or headset and retry."
        self.listing("Audio output", detail, choices, self.sound)

    def route(self, card, profile):
        if self.audio.hdmi(card, profile):
            self.show("HDMI audio", "Checking available outputs…", [("Go back", self.sound)], self.sound)
            self.later(1, self.outputs)
        else:
            self.unavailable()

    def output(self, name):
        if self.audio.select(name):
            self.sound()
        else:
            self.unavailable()
