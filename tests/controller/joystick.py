"""Guest-only uinput fixture. One synthetic pad, fixed buttons and no host pass-through."""
import os
from pathlib import Path
import time
import tty

from evdev import UInput, AbsInfo, ecodes as E

KEYS = [E.BTN_SOUTH, E.BTN_EAST, E.BTN_NORTH, E.BTN_WEST, E.BTN_TL, E.BTN_TR,
        E.BTN_START, E.BTN_SELECT, E.BTN_MODE, E.BTN_THUMBL, E.BTN_THUMBR]
SIGNALS = {
    "u": (E.EV_ABS, E.ABS_HAT0Y, -1), "d": (E.EV_ABS, E.ABS_HAT0Y, 1),
    "l": (E.EV_ABS, E.ABS_HAT0X, -1), "r": (E.EV_ABS, E.ABS_HAT0X, 1),
    "a": (E.EV_KEY, E.BTN_SOUTH, 1), "b": (E.EV_KEY, E.BTN_EAST, 1),
    "s": (E.EV_KEY, E.BTN_START, 1), "h": (E.EV_KEY, E.BTN_MODE, 1),
}


def axis(code, low, high, flat=0):
    return code, AbsInfo(0, low, high, 0, flat, 0)


def connect():
    axes = [axis(i, -32768, 32767, 128) for i in (E.ABS_X, E.ABS_Y, E.ABS_RX, E.ABS_RY)]
    axes += [axis(i, 0, 255) for i in (E.ABS_Z, E.ABS_RZ)]
    axes += [axis(i, -1, 1) for i in (E.ABS_HAT0X, E.ABS_HAT0Y)]
    pad = UInput({E.EV_KEY: KEYS, E.EV_ABS: axes}, name="Synthetic pad",
                 vendor=0xf0ab, product=0x1234, version=1, bustype=E.BUS_USB)
    info = Path(pad.device.path).stat()
    tags = Path("/run/udev/data") / f"c{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}"
    for _ in range(25):
        time.sleep(.2)
        if tags.is_file() and "E:ID_INPUT_JOYSTICK=1" in tags.read_text().splitlines():
            return pad
    raise ValueError("no joystick classification")


def main():
    block = Path("/sys/block/vda")
    if ((block / "serial").read_text().strip() != "teleos-pad-test" or
            (block / "ro").read_text().strip() != "1" or Path("/sys/block/vdb").exists()):
        raise SystemExit(1)
    fd = os.open("/dev/ttyS1", os.O_RDWR | os.O_NOCTTY)
    tty.setraw(fd)
    pad = None
    os.write(fd, b"ready\n")
    while True:
        data = os.read(fd, 1)
        if not data:
            return
        key = data.decode("ascii")
        if key == "+" and pad is None:
            pad = connect()
        elif key == "-" and pad:
            pad.close()
            pad = None
        elif key.lower() in SIGNALS and pad:
            kind, code, value = SIGNALS[key.lower()]
            pad.write(kind, code, value)
            pad.syn()
            # Under full emulation the game may sample slower than the panel.
            time.sleep(1.15 if key.isupper() else .15)
            pad.write(kind, code, 0)
            pad.syn()
        else:
            raise ValueError("unexpected input")
        os.write(fd, data)


if __name__ == "__main__":
    main()
