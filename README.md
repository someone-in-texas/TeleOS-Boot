# TeleOS Boot

Boot a PC straight into [TeleOS](https://teleos.games/). This live ISO
starts the console in full screen and includes **Comet Run**. You can play
offline without an account or a desktop installation.

**3.0.3 · Developer Preview 1 · build 7 · Debian x86-64 · UEFI**

**This preview ships as source.** [Build the ISO](#build-from-a-clean-checkout)
to try it now. A downloadable ISO is planned for an upcoming release.

[Boot guides](https://teleos.games/developers/boot/) · [Try a VM](https://teleos.games/developers/boot/vm/) · [Test a device](https://teleos.games/developers/boot/device/) · [All install options](https://teleos.games/install/)

![TeleOS Home with Comet Run selected and the Add Game tile beside it](docs/screenshots/home.png)

| Boot menu | Comet Run |
| --- | --- |
| ![Ready to play with Try TeleOS selected](docs/screenshots/boot.png) | ![A ship boosting through the canyon on the First Light course](docs/screenshots/comet-run.png) |

## Is Boot for me?

Try Boot in a virtual machine if you're exploring a dedicated console or
building your own device. The TeleOS team will also test this release on
physical hardware. You're welcome to try a live USB on a spare x86-64
UEFI PC and share what works. Start with a VM, keep backups and follow the
[device testing guide](https://teleos.games/developers/boot/device/).
This preview has no disk installer or list of certified devices.

For a Windows
or Linux desktop, use [TeleOS Universal](https://github.com/someone-in-texas/TeleOS-Universal).
For a Mac, see [TeleOS for Mac](https://github.com/someone-in-texas/TeleOS-for-Mac).

**Try TeleOS keeps changes in memory. Restarting or shutting down clears
new games, settings and saves.** To test persistence across boots, use a
[disposable VM volume](docs/development.md#experimental-vm-storage) with
synthetic data. The default VM has no network adapter, shared folder or
access to host drives.

## Play

From a [prepared checkout](#build-from-a-clean-checkout) with a selected ISO, run

```sh
python3 boot.py boot
```

Let **Try TeleOS** open Home or press Escape to stay at the Boot menu.
**System settings** opens the network, Bluetooth, display and sound controls.
**Play with gamepads** asks for permission to use controller input and rumble
for the session. The default VM provides a keyboard and pointer.

1. Open **Comet Run → Campaign**. Pick an empty file, enter a test pilot
   name and press Enter. Steer with the arrow keys and boost with Space.
2. Press Ctrl+Enter for Home. Choose **Resume** to return to your flight.
   Under slow emulation, pause with Escape before going Home. When you
   come back, choose **Resume** in the game's pause menu too.
3. Choose **Save & leave** from the pause menu. Wait for the course list,
   then return Home. If you see **Save not confirmed**, check the last
   checkpoint in **Settings → Save Data**.
4. Close the game with Ctrl+Shift+W and confirm. Press Ctrl+Q to return
   to Boot. Choose **Power → Shut down** and wait for the VM to close.

## Settings, games and updates

A fresh library opens in full screen. Change **Settings → Display → Start in
full screen** to choose how future sessions open. F11 changes the current
window. From Home, **Settings → System → System settings** opens the same
device controls as the Boot menu.

- Use `python3 boot.py boot --network` to give the VM a wired connection.
  Leave it off for offline play.
- With a supported gamepad, open **Discover** and select a free game from
  a trusted shop. Choose **Check Preview…** if needed. Release all controls,
  press Right, release and confirm with A. Review **Install…** or **Update…**
  separately with the same gesture. A keyboard or mouse review requires
  windowed mode.
- Press **Up** from the first shelf for shop options. Move Left or Right
  and choose with A. Down or B returns to your game. **X** toggles the
  wishlist heart and **Y** opens Refresh. Check the catalog version beside
  the refresh status. A trusted shop can offer a one-time controller check.
- Gallery 1.2.8 includes source history. If you see **Source Change
  Pending**, choose **Review New Source** when online. You can cancel and
  keep playing. [Switching an installed game’s update source](docs/updates.md#review-a-game-that-moved)
  takes a second review. Read **Settings → Help & About → TeleOS Developer
  Log** for changes in this version.
- Upgrading from Boot 3.0.2 requires a [new ISO](docs/updates.md#moving-to-boot-303).
  Use the explicit copy upgrade for a build 6 test volume. Keep the earlier
  image and its untouched volume together for rollback.
- On a configured image, choose **TeleOS updates → Check for updates**.
  Review the build, select **Install for next launch**, close games and
  quit to Boot. Reopen the console. **Use ISO version** restores the bundled
  console and keeps games and saves. The base ISO stays read-only. There is
  no public update service configured. See [console updates](docs/updates.md).
- Like game installs, a console update lasts only until poweroff or restart
  in **Try TeleOS**. Use an [experimental VM volume](docs/development.md#experimental-vm-storage)
  to test keeping the library and the update across boots.

## Build from a clean checkout

Use Git, Python 3.9+, Node.js 24, curl, cpio, QEMU system x86-64 and
Tesseract 5 with English data. Allow 12 GiB free after fetching, plus
space for retained images and tests. Each Linux guest uses 6 GiB of RAM.
Run the Python entry point as a regular user. The build scripts inside
`builder/` are for disposable guests only.

Use a new directory. Boot fetches the [pinned Universal console and
Platform sources](docs/decision.md) automatically.

```sh
git clone https://github.com/someone-in-texas/TeleOS-Boot.git
cd TeleOS-Boot
python3 boot.py doctor
python3 boot.py fetch
python3 boot.py verify
python3 boot.py build
python3 boot.py boot --check
python3 boot.py test --suite console
```

On the first run, `doctor` lists missing downloads. Resolve any missing
tools, then run `fetch`. The first build selects the image automatically. Each build creates a
folder under `.local/runs/` with the ISO, checksum, manifest, packages
and notices. Check `build.json` for package test results. To select a
different build, run `python3 boot.py use FOLDER`.

The [developer guide](docs/development.md) covers Apple Silicon emulation,
Linux KVM, reproducible builds, testing and recovery. The [integration
notes](docs/decision.md) identify the source revisions and test scope.
This preview targets 64-bit UEFI with Secure Boot off. Graphics, Wi-Fi,
Bluetooth, sound and controllers vary by device. Keep your normal startup
disk and firmware settings intact and use a one-time boot menu.

## License and independent devices

Boot code and documentation text use the [MIT license](LICENSE).
You can build and sell a device running TeleOS or your own fork.
“Powered by TeleOS” is welcome where accurate. Identify the maker and
support provider, and avoid implying project endorsement.

See [NOTICE](NOTICE) for bundled software and redistribution. The
[screenshot media notice](docs/screenshots/NOTICE) covers the TeleOS
and Comet Run artwork shown above.
