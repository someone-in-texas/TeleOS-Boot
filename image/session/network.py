"""NetworkManager operations for an active, local player. No secret on argv."""
from dataclasses import dataclass
import re
import time
import uuid

from devices import caption

NM = "org.freedesktop.NetworkManager"
ROOT = "/org/freedesktop/NetworkManager"
DEVICE = NM + ".Device"
WLAN = DEVICE + ".Wireless"
ACCESS = NM + ".AccessPoint"
SETTINGS = NM + ".Settings"
PROFILE = SETTINGS + ".Connection"
ACTIVE = NM + ".Connection.Active"
WIRELESS = "802-11-wireless"
SECURITY = WIRELESS + "-security"
PROPERTIES = "org.freedesktop.DBus.Properties"


@dataclass(frozen=True)
class Network:
    path: str
    ssid: bytes
    method: str
    strength: int

    @property
    def title(self):
        return caption(self.ssid.decode("utf-8", "replace"), 25)


def network(path, props):
    raw = bytes(props.get("Ssid", b""))
    if not 0 < len(raw) <= 32 or not any(raw):
        return None
    flags = int(props.get("WpaFlags", 0)) | int(props.get("RsnFlags", 0))
    if flags & 0x100:
        method = "wpa-psk"
    elif flags & 0x400:
        method = "sae"
    elif flags or int(props.get("Flags", 0)) & 1:
        method = "unsupported"
    else:
        method = "open"
    return Network(path, raw, method, int(props.get("Strength", 0)))


def password_ok(method, password):
    length = len(password.encode("utf-8"))
    if method == "open":
        return not password
    if method == "sae":
        return 1 <= length <= 63
    return method == "wpa-psk" and (8 <= length <= 63 or
                                    bool(re.fullmatch("[a-fA-F0-9]{64}", password)))


def owned(settings):
    connection = settings.get("connection", {})
    return (connection.get("type") == WIRELESS and connection.get("uuid") and
            connection.get("id") == "TeleOS Boot " + connection["uuid"] and
            list(connection.get("permissions", [])) == ["user:player:"])


class Wifi:
    def __init__(self, bus):
        import dbus
        self.dbus = dbus
        self.bus = bus
        self.radio = None
        self.pending = None

    def _proxy(self, path, interface):
        if not self.bus.name_has_owner(NM):
            raise OSError("network service unavailable")
        obj = self.bus.get_object(NM, path, introspect=False)
        return self.dbus.Interface(obj, interface)

    def _get(self, path, iface, key):
        return self._proxy(path, PROPERTIES).Get(iface, key, signature="ss", timeout=3)

    def status(self):
        self.radio = None
        wired = False
        connected = False
        for device in self._proxy(ROOT, NM).GetDevices(timeout=3):
            kind = self._get(device, DEVICE, "DeviceType")
            active = self._get(device, DEVICE, "State") == 100
            if kind == 1:
                wired |= active
            if kind == 2 and (self.radio is None or active):
                self.radio = device
                connected = active
        if self.radio is None:
            state = "absent"
        elif not self._get(ROOT, NM, "WirelessHardwareEnabled"):
            state = "blocked"
        elif not self._get(ROOT, NM, "WirelessEnabled"):
            state = "off"
        else:
            state = "connected" if connected else "ready"
        return wired, state

    def enable(self):
        self._proxy(ROOT, PROPERTIES).Set(NM, "WirelessEnabled", self.dbus.Boolean(True),
                                          signature="ssv", timeout=4)

    def scan(self):
        last = self._get(self.radio, WLAN, "LastScan")
        # NetworkManager throttles repeated scan requests.
        if last < 0 or time.clock_gettime(time.CLOCK_BOOTTIME) * 1000 - last > 10000:
            self._proxy(self.radio, WLAN).RequestScan({}, signature="a{sv}", timeout=4)
            return last
        return None

    def scanned(self, previous):
        return previous is None or self._get(self.radio, WLAN, "LastScan") > previous

    def access(self, path):
        return network(path, self._proxy(path, PROPERTIES).GetAll(ACCESS, signature="s", timeout=3))

    def nearby(self):
        found = {}
        for path in self._proxy(self.radio, WLAN).GetAllAccessPoints(timeout=3)[:128]:
            try:
                row = self.access(path)
            except self.dbus.DBusException:
                continue  # The AP left between enumeration and inspection.
            if row:
                key = row.ssid, row.method
                if key not in found or row.strength > found[key].strength:
                    found[key] = row
        return sorted(found.values(), key=lambda row: -row.strength)

    def connect(self, row, password):
        if self.pending or not password_ok(row.method, password):
            raise ValueError("unsupported credentials")
        current = self.access(row.path)
        if not current or (current.ssid, current.method) != (row.ssid, row.method):
            raise ValueError("network changed")
        db = self.dbus
        identity = str(uuid.uuid4())
        options = {
            "connection": {"type": WIRELESS, "id": "TeleOS Boot " + identity, "uuid": identity,
                           "autoconnect": db.Boolean(False),
                           "permissions": db.Array(["user:player:"], signature="s")},
            WIRELESS: {"ssid": db.ByteArray(row.ssid), "mode": "infrastructure"},
        }
        if row.method != "open":
            options[SECURITY] = {"key-mgmt": row.method, "psk": password}
        profile, active, _ = self._proxy(ROOT, NM).AddAndActivateConnection2(
            options, self.radio, row.path, {"persist": "memory"}, signature="a{sa{sv}}ooa{sv}", timeout=6)
        self.pending = (profile, active, True)

    def saved(self):
        found = {}
        for path in self._proxy(ROOT + "/Settings", SETTINGS).ListConnections(timeout=3):
            try:
                config = self._proxy(path, PROFILE).GetSettings(timeout=3)
            except self.dbus.DBusException:
                continue
            if owned(config):
                name = bytes(config[WIRELESS]["ssid"]).decode("utf-8", "replace")
                found[path] = caption(name)
        return found

    def reuse(self, profile):
        if profile not in self.saved() or self.pending:
            raise ValueError("unknown network")
        active = self._proxy(ROOT, NM).ActivateConnection(profile, self.radio, "/",
                                                          signature="ooo", timeout=5)
        self.pending = (profile, active, False)

    def state(self):
        _, active, _ = self.pending
        status = self._get(active, ACTIVE, "State")
        if status == 2:
            self.pending = None
            return "connected"
        return "waiting" if status == 1 else "failed"

    def disconnect(self):
        self._proxy(self.radio, DEVICE).Disconnect(timeout=4)

    def forget(self, profile):
        if profile not in self.saved():
            raise ValueError("unknown network")
        self._proxy(profile, PROFILE).Delete(timeout=4)

    def cancel(self):
        if self.pending:
            profile, active, fresh = self.pending
            self.pending = None
            try:
                self._proxy(ROOT, NM).DeactivateConnection(active, signature="o", timeout=3)
            finally:
                if fresh:
                    self.forget(profile)
