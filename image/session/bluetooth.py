"""Bluetooth administration exists only while the Boot panel is open."""
from dataclasses import dataclass
import re

from devices import caption

BLUEZ = "org.bluez"
ADAPTER = BLUEZ + ".Adapter1"
DEVICE = BLUEZ + ".Device1"
AGENT = BLUEZ + ".Agent1"
MANAGER = BLUEZ + ".AgentManager1"
OBJECTS = "org.freedesktop.DBus.ObjectManager"
PROPERTIES = "org.freedesktop.DBus.Properties"
PATH = "/org/teleos/BootPairing"


@dataclass(frozen=True)
class Accessory:
    path: str
    title: str
    paired: bool
    connected: bool


def accessories(objects, adapter):
    result = []
    for path, interfaces in objects.items():
        info = interfaces.get(DEVICE)
        if not info or info.get("Adapter") != adapter or info.get("Blocked"):
            continue
        name = caption(info.get("Name") or info.get("Alias") or "Bluetooth device", 30)
        if re.fullmatch(r"([a-fA-F0-9]{2}[:-]){5}[a-fA-F0-9]{2}", name):
            name = "Bluetooth device"
        result.append(Accessory(path, name, bool(info.get("Paired")), bool(info.get("Connected"))))
    return sorted(result, key=lambda d: (not d.connected, not d.paired, d.title))


def agent(bus, allowed, prompt, display):
    import dbus.service

    class Denied(dbus.DBusException):
        _dbus_error_name = "org.bluez.Error.Rejected"

    class Agent(dbus.service.Object):
        def __init__(self):
            self.owner = bus.get_name_owner(BLUEZ)
            super().__init__(bus, PATH)

        def check(self, sender, device):
            if not allowed or self.owner != sender or device != allowed:
                raise Denied("Unexpected request")

        def ask(self, sender, device, message, success, error):
            self.check(sender, device)
            prompt(message, success, lambda: error(Denied("Pairing declined")))

        @dbus.service.method(AGENT, in_signature="", out_signature="", sender_keyword="sender")
        def Release(self, sender=None):
            self.check(sender, allowed)

        @dbus.service.method(AGENT, in_signature="", out_signature="", sender_keyword="sender")
        def Cancel(self, sender=None):
            self.check(sender, allowed)

        @dbus.service.method(AGENT, in_signature="ouq", out_signature="", sender_keyword="sender")
        def DisplayPasskey(self, device, code, entered, sender=None):
            self.check(sender, device)
            display(f"{code:06d}")

        @dbus.service.method(AGENT, in_signature="os", out_signature="", sender_keyword="sender")
        def DisplayPinCode(self, device, code, sender=None):
            self.check(sender, device)
            display(caption(code, 16))

        @dbus.service.method(AGENT, in_signature="ou", out_signature="", sender_keyword="sender",
                             async_callbacks=("success", "error"))
        def RequestConfirmation(self, device, code, success, error, sender=None):
            self.ask(sender, device, f"Do both devices show {code:06d}?", success, error)

        @dbus.service.method(AGENT, in_signature="o", out_signature="", sender_keyword="sender",
                             async_callbacks=("success", "error"))
        def RequestAuthorization(self, device, success, error, sender=None):
            self.ask(sender, device, "Allow pairing with this device?", success, error)

        @dbus.service.method(AGENT, in_signature="os", out_signature="", sender_keyword="sender",
                             async_callbacks=("success", "error"))
        def AuthorizeService(self, device, uuid, success, error, sender=None):
            self.ask(sender, device, "Allow this device to connect?", success, error)

    return Agent()


class Bluetooth:
    def __init__(self, bus):
        import dbus
        self.dbus = dbus
        self.bus = bus
        self.adapter = None
        self.scanning = None
        self.pairing = None
        self.agent = None

    def _proxy(self, path, iface):
        return self.dbus.Interface(self.bus.get_object(BLUEZ, path, introspect=False), iface)

    def objects(self):
        # With no adapter systemd skips bluetoothd. Do not await D-Bus
        # activation for a service that cannot start.
        if not self.bus.name_has_owner(BLUEZ):
            return {}
        return self._proxy("/", OBJECTS).GetManagedObjects(timeout=3)

    def status(self):
        objects = self.objects()
        choices = [(path, obj[ADAPTER]) for path, obj in objects.items() if ADAPTER in obj]
        if not choices:
            self.adapter = None
            return "absent"
        self.adapter, props = max(choices, key=lambda item: bool(item[1].get("Powered")))
        return "ready" if props.get("Powered") else "off"

    def enable(self):
        self._proxy(self.adapter, PROPERTIES).Set(ADAPTER, "Powered", self.dbus.Boolean(True),
                                                  signature="ssv", timeout=5)

    def scan(self):
        if not self.scanning:
            self._proxy(self.adapter, ADAPTER).StartDiscovery(timeout=5)
            self.scanning = self.adapter

    def stop(self):
        if self.scanning:
            path, self.scanning = self.scanning, None
            self._proxy(path, ADAPTER).StopDiscovery(timeout=4)

    def devices(self):
        return accessories(self.objects(), self.adapter)

    def known(self, device):
        if device not in self.devices():
            raise ValueError("device changed")

    def connect(self, device, success, failure):
        self.known(device)
        self._proxy(device.path, DEVICE).Connect(reply_handler=success, error_handler=failure, timeout=20)

    def disconnect(self, device):
        self.known(device)
        self._proxy(device.path, DEVICE).Disconnect(timeout=5)

    def disconnect_if_present(self, device):
        if any(item.path == device.path for item in self.devices()):
            self._proxy(device.path, DEVICE).Disconnect(timeout=4)

    def forget(self, device):
        self.known(device)
        self._proxy(self.adapter, ADAPTER).RemoveDevice(device.path, signature="o", timeout=5)

    def pair(self, device, prompt, display, success, failure):
        self.known(device)
        if self.pairing or device.paired:
            raise ValueError("already pairing")
        self.agent = agent(self.bus, device.path, prompt, display)
        self.pairing = device.path
        self._proxy("/org/bluez", MANAGER).RegisterAgent(PATH, "DisplayYesNo", signature="os", timeout=5)
        self._proxy(device.path, DEVICE).Pair(reply_handler=success, error_handler=failure, timeout=50)

    def trust(self):
        if self.pairing:
            self._proxy(self.pairing, PROPERTIES).Set(DEVICE, "Trusted", self.dbus.Boolean(True),
                                                      signature="ssv", timeout=3)

    def finish(self, cancel=False):
        path, self.pairing = self.pairing, None
        if cancel and path:
            try:
                self._proxy(path, DEVICE).CancelPairing(timeout=3)
            except self.dbus.DBusException:
                pass
        if self.agent:
            try:
                self._proxy("/org/bluez", MANAGER).UnregisterAgent(PATH, signature="o", timeout=3)
            finally:
                self.agent.remove_from_connection()
                self.agent = None
