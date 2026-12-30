# TeleOS Boot

Boot a PC straight into [TeleOS](https://teleos.games/). This live ISO
starts the console in full screen and includes **Comet Run**. You can play
offline without an account or a desktop installation.

**3.0.2 · Developer Preview 1 · build 4 · Debian x86-64 · UEFI**

[Build for a VM](docs/development.md#first-build) · [All install options](https://teleos.games/install/) · [Developer guides](https://teleos.games/developers/)

![TeleOS Home with Comet Run selected and the Add Game tile beside it](docs/screenshots/home.png)

| Boot menu | Comet Run |
| --- | --- |
| ![Ready to play with Try TeleOS selected](docs/screenshots/boot.png) | ![A ship boosting through the canyon on the First Light course](docs/screenshots/comet-run.png) |

## Is Boot for me?

Try Boot in a virtual machine if you're exploring a dedicated console or
building your own device. This preview has no disk installer. For a Windows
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

## Build from a clean checkout

Use Git, Python 3.9+, Node.js 24, curl, cpio, QEMU system x86-64 and
Tesseract 5 with English data. Allow 12 GiB free after fetching, plus
space for retained images and tests. Each Linux guest uses 6 GiB of RAM.
Run the Python entry point as a regular user. The build scripts inside
`builder/` are for disposable guests only.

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

The first build selects the image automatically. Each build creates a
folder under `.local/runs/` with the ISO, checksum, manifest, packages
and notices. Check `build.json` for package test results. To select a
different build, run `python3 boot.py use FOLDER`.

The [developer guide](docs/development.md) covers Apple Silicon emulation,
Linux KVM, reproducible builds, testing and recovery. The [integration
notes](docs/decision.md) identify the source revisions and test scope.
Secure Boot, real disks, GPU performance, radios, audio hardware and
physical controllers still need hardware testing.

## License and independent devices

Boot code and documentation text use the [MIT license](LICENSE).
You can build and sell a device running TeleOS or your own fork.
“Powered by TeleOS” is welcome where accurate. Identify the maker and
support provider, and avoid implying project endorsement.

See [NOTICE](NOTICE) for bundled software and redistribution. The
[screenshot media notice](docs/screenshots/NOTICE) covers the TeleOS
and Comet Run artwork shown above.
