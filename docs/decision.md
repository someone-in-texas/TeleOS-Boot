# Live preview decision

Boot 3.0.2 build 6 uses Universal build 99 from
[boot-integration](https://github.com/someone-in-texas/TeleOS-Universal/tree/boot-integration)
at the reviewed commit in
[the lock](../sources.lock.json), based directly on public build 98 at
`e75cb0478c695eb25700dbf858decf135e8e0505`. Its contract selects Platform
`9ed71917bb9fa2ae61b94f0d680d8241f228429a`. The historical Mac reference
in that contract stays pinned. The Boot preview has its own build number.
No changes to Platform's strict workspace schema, desktop targets, release
records, catalogs or update channels are required.

Use a disposable Debian 13.8 (trixie) amd64 builder under QEMU. Assemble a
SquashFS and a UEFI hybrid ISO with Debian tools. Stock
[live-boot](https://manpages.debian.org/trixie/live-boot-doc/live-boot.7.en.html)
can fall back to searching block devices when a requested medium is missing.
Use a dedicated early boot path instead. Avoid the general desktop, storage
discovery, automatic user configuration and administrative grants. Test using
a different VM with a fresh firmware store, no NIC and no host volumes.
An Apple Silicon host needs full-system x86-64 emulation for this test.
Package identities and input hashes are reproducibility boundaries. Compare
two independent builds before making any claim about identical ISO bytes.

Use the standalone Electron 45.8.2 runtime and Comet Run 5.0.0. The guest
packages clean committed Universal source. Boot enables its managed channel
helper. Universal owns the full-screen preference, trusted controller review,
and a Boot-only link to one unprivileged settings program. Keep arbitrary
file reviews, new trust decisions and manual imports windowed. Universal owns
Home, the library, controller mappings and Universal Saves. Device input and
rumble require an affirmative choice. Keep network, Bluetooth, display, sound
and system power outside game IPC. Quitting the app returns to the session.
The console library and the separate Progress-v1 catalog both matter.

| Check | Related Platform evidence | Required execution |
| --- | --- | --- |
| Contract, media, starter and package identity | BUILD-02/03/05/06, CART-06 | Static checks, then Linux smoke |
| Offline Home, keyboard, focus and fullscreen | HOME-01/02/04/07, HOST-02/04 | Visible UEFI optical and USB boots |
| Flight, suspend, resume and deliberate quit | WEB-03/05/06/09, MENU-01/05, HOST-05 | Emulated interaction plus physical follow-up |
| Consent, order and reconnect | PAD-05/07/08/11/17 | Simulated first, separate physical observation |
| Trusted installs and game updates | SHOP and UPD checks | Native helper with synthetic listings, then physical input |
| [Console activation and recovery](updates.md) | Boot-specific | Signed update and three UEFI boots on synthetic storage |
| Try, portable recovery and exchange | Save checks S02–S05 and S07–S10 | Disposable writable disks, two cold boots |
| Hardware and desktop parity | Independent upstream gates | No credit from Boot |

Windows and Linux x64 and ARM64, voluntary Mac development and the native
Mac edition keep their own defaults, verification and release decisions.
Boot evidence stays here. System firmware, graphics, sound, Wi-Fi, Bluetooth,
gamepads and real disk safety require separate hardware evidence.
