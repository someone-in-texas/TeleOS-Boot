"""Trusted, optional, time-limited connection pages for the Boot session."""
import time

import dbus

from bluetooth import Bluetooth
from network import Wifi, password_ok


class Connections:
    def system_bus(self):
        if self.bus is None:
            self.bus = dbus.SystemBus(private=True)
            # Closing the private bus before launch must not take down
            # the opening screen on the next GTK event loop iteration.
            self.bus.set_exit_on_disconnect(False)
        return self.bus

    def cleanup(self):
        # On every exit, request cancellation of outstanding host operations.
        actions = []
        if self.wifi:
            actions.append(self.wifi.cancel)
        if self.blue:
            actions += [self.blue.stop, lambda: self.blue.finish(cancel=True)]
        for action in actions:
            try:
                action()
            except (dbus.DBusException, ValueError, OSError):
                continue

    def network(self):
        if not self.wifi:
            self.wifi = Wifi(self.system_bus())
        self.cleanup()
        wired, state = self.wifi.status()
        message = "Wired connection active.\n" if wired else "No wired connection.\n"
        message += {"absent": "No Wi-Fi adapter found.", "off": "Wi-Fi is off.",
                    "blocked": "Wi-Fi is blocked. Check the radio switch.",
                    "ready": "Wi-Fi is available.", "connected": "Wi-Fi connected."}[state]
        actions = []
        if state == "off":
            actions.append(("Turn Wi-Fi on", self.enable_wifi))
        if state in ("ready", "connected"):
            actions.append(("Scan for Wi-Fi", self.scan_wifi))
            if state == "connected":
                actions.append(("Disconnect Wi-Fi", self.disconnect_wifi))
            actions.append(("Saved this session", self.saved))
        actions += [("Check again", self.network), ("Go back", self.settings)]
        self.show("Network", message, actions, self.settings)

    def enable_wifi(self):
        self.wifi.enable()
        self.network()

    def disconnect_wifi(self):
        self.wifi.disconnect()
        self.network()

    def saved(self):
        choices = [(title, lambda key=key, title=title: self.saved_network(key, title))
                   for key, title in self.wifi.saved().items()]
        message = "Connections clear on shutdown." if choices else "No connections saved in this session."
        self.listing("Saved Wi-Fi", message, choices, self.network)

    def saved_network(self, key, title):
        def forget():
            self.wifi.forget(key)
            self.saved()

        def reconnect():
            self.wifi.reuse(key)
            self.connecting()

        self.show("Saved network", title, [("Go back", self.saved),
                  ("Connect", reconnect), ("Forget this network", forget)], self.saved)

    def scan_wifi(self):
        previous = self.wifi.scan()
        until = time.monotonic() + 12

        def update():
            if not self.wifi.scanned(previous) and time.monotonic() < until:
                return True
            choices = []
            for row in self.wifi.nearby():
                status = {"wpa-psk": "Locked", "sae": "Locked", "open": "Open",
                          "unsupported": "Unsupported"}[row.method]
                choices.append((row.title + "  ·  " + status, lambda row=row: self.join(row)))
            message = "Connections clear on shutdown." if choices else "No networks found. Move closer and retry."
            self.listing("Choose Wi-Fi", message, choices + [("Scan again", self.scan_wifi)], self.network)
            return False

        self.show("Scanning for Wi-Fi", "Looking for nearby networks…",
                  [("Cancel", self.network)], self.network)
        self.later(.6, update)

    def join(self, row):
        def submit(value):
            if not password_ok(row.method, value):
                self.summary.set_text("Check your password length, then try again.")
                return
            self.show("Connecting", row.title, [("Cancel", self.network)], self.network)
            self.wifi.connect(row, value)
            self.connecting()

        if row.method == "unsupported":
            self.show("Wi-Fi unavailable", "This network requires a different sign-in method.",
                      [("Other networks", self.scan_wifi)], self.network)
        elif row.method == "open":
            self.show("Open Wi-Fi", f"{row.title}\nThis connection is not encrypted.",
                      [("Go back", self.network), ("Connect", lambda: submit(""))], self.network)
        else:
            self.keyboard("Wi-Fi password", row.title, submit, self.network)

    def connecting(self):
        until = time.monotonic() + 30

        def watch():
            try:
                state = self.wifi.state()
            except dbus.DBusException:
                state = "failed"
            if state == "connected":
                self.network()
            elif state == "failed" or time.monotonic() >= until:
                self.cleanup()
                self.show("Couldn’t connect", "Check your password and signal, then try again.",
                          [("Retry", self.scan_wifi), ("Go back", self.network)], self.network)
            else:
                return True
            return False

        self.show("Connecting", "Checking your Wi-Fi connection…", [("Cancel", self.network)], self.network)
        self.later(.8, watch)

    def bluetooth(self):
        self.cleanup()
        if not self.blue:
            self.blue = Bluetooth(self.system_bus())
        try:
            state = self.blue.status()
        except dbus.DBusException:
            state = "absent"
        message = {"ready": "Pairings last for this session. Use a wired keyboard or pad during setup.",
                   "absent": "Bluetooth is unavailable. Check the adapter and the radio switch.",
                   "off": "Bluetooth is off. Check the radio switch if it won’t turn on."}[state]
        choices = []
        if state == "ready":
            choices = [("Find devices", self.discover), ("Paired devices", lambda: self.accessories(True))]
        elif state == "off":
            choices = [("Turn Bluetooth on", self.enable_blue)]
        self.show("Bluetooth", message, choices + [("Check again", self.bluetooth),
                  ("Go back", self.settings)], self.settings)

    def enable_blue(self):
        self.blue.enable()
        self.bluetooth()

    def discover(self):
        self.blue.scan()
        until = time.monotonic() + 20

        def results():
            self.blue.stop()
            self.accessories(False)

        def watch():
            seconds = round(until - time.monotonic())
            if seconds <= 0:
                results()
                return False
            self.summary.set_text(f"Put your accessory in pairing mode.\nDiscovery stops in {seconds} s.")
            return True

        self.show("Finding devices", "Put your accessory in pairing mode.\nDiscovery stops in 20 s.",
                  [("Show devices now", results), ("Cancel", self.bluetooth)], self.bluetooth)
        self.later(1, watch)

    def accessories(self, paired):
        devices = [device for device in self.blue.devices() if device.paired == paired]
        choices = [(device.title + ("  ·  On" if device.connected else ""),
                    lambda d=device: self.accessory(d)) for device in devices]
        message = "Choose your accessory." if devices else "No matching devices. Check power and try again."
        self.listing("Paired devices" if paired else "Nearby devices", message,
                     choices + [("Find devices", self.discover)], self.bluetooth)

    def accessory(self, device):
        def disconnect():
            self.blue.disconnect(device)
            self.accessories(True)

        def forget():
            self.blue.forget(device)
            self.bluetooth()

        def confirm():
            self.show("Forget device?", device.title + "\nYou’ll need to pair again.",
                      [("Cancel", self.bluetooth), ("Forget", forget)], self.bluetooth)

        choices = [("Go back", self.bluetooth)]
        detail = device.title
        if not device.paired:
            detail += "\nAllow pairing and reconnection for this session."
            choices.append(("Pair and connect", lambda: self.pair(device)))
        else:
            if device.connected:
                choices.append(("Disconnect", disconnect))
            else:
                choices.append(("Connect", lambda: self.connect_device(device)))
            choices.append(("Forget device", confirm))
        self.show("Bluetooth device", detail, choices, self.bluetooth)

    def connect_device(self, device):
        def cancel():
            try:
                self.blue.disconnect_if_present(device)
            finally:
                self.bluetooth()

        self.show("Connecting", device.title, [("Cancel", cancel)], cancel)
        generation = self.generation

        def done():
            if generation == self.generation:
                self.select(self.bluetooth)

        def failed(_):
            if generation == self.generation:
                self.unavailable()

        self.blue.connect(device, done, failed)

    def pair(self, device):
        def active():
            return self.blue.pairing == device.path

        def error(*_):
            if active():
                self.cleanup()
                self.show("Pairing stopped", "Check the accessory and try again.",
                          [("Try again", self.discover), ("Go back", self.bluetooth)], self.bluetooth)

        def success():
            if not active():
                return
            try:
                self.blue.trust()
                self.blue.finish()
                current = next((d for d in self.blue.devices() if d.path == device.path and d.paired), None)
                if current and not current.connected:
                    self.connect_device(current)
                elif current:
                    self.bluetooth()
                else:
                    self.unavailable()
            except (dbus.DBusException, ValueError, OSError):
                self.unavailable()

        def display(code):
            if active():
                waiting("Enter " + code + " on the accessory, then press Enter.")

        def prompt(message, approve, reject):
            def no():
                reject()
                self.bluetooth()

            def yes():
                approve()
                waiting("Finishing pairing…")

            if active():
                self.show("Confirm pairing", device.title + "\n" + message,
                          [("Cancel", no), ("Allow", yes)], no)
            else:
                reject()

        def waiting(message):
            self.show("Pairing", device.title + "\n" + message, [("Cancel", self.bluetooth)], self.bluetooth)

        waiting("Keep the device nearby. Pairing stops after 50 s.")
        self.blue.pair(device, prompt, display, success, error)
