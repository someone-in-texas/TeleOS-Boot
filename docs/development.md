# Developing TeleOS Boot

Run `boot.py` as a regular user in a clean, separate Boot checkout.
The startup scripts in `builder/`, `apple/`, `image/` and `tests/controller/` configure guest systems.
**Never run them on a host.** Keep existing installations and real data
out of the work area. No sibling, contributor mode or global Git change
is needed.

## First build

Clone [TeleOS Boot](https://github.com/someone-in-texas/TeleOS-Boot)
into a new directory. This release is source-only. A downloadable ISO
is planned for an upcoming release. The [lock](../sources.lock.json)
selects a specific public commit from Universal’s
[boot-integration branch](https://github.com/someone-in-texas/TeleOS-Universal/tree/boot-integration),
its Portable library baseline and the Boot build. Universal selects the
Platform revision. Fetch verifies the committed files in separate checkouts.
Keep personal checkouts, developer settings and existing installations out of
the build.

Use Git, curl, Python 3.9+, Node.js 24, cpio, QEMU system x86-64 with
q35, virtio graphics and PNG support, plus Tesseract 5 with English data. Allow
about 1.2 GiB of downloads plus sources, 12 GiB free for a build and
6 GiB guest RAM. Retained builds, evidence and test disks take extra space.

- **macOS** uses Cocoa and optional CoreAudio output. Apple Silicon uses
  full-system x86-64 emulation for the builder and the live ISO.
- **Linux x64** uses KVM with existing access, otherwise emulation.
  For interactive use, choose graphical QEMU with PulseAudio support.
  PipeWire's PulseAudio service uses the same backend.
- Use `--mute` to omit the audio card. If QEMU is outside PATH, the ignored
  `boot.local.json` accepts an absolute `qemu` executable path and optional
  `firmwareDir` for its data files. OVMF comes from pinned Debian inputs.

```sh
python3 boot.py doctor
python3 boot.py fetch
python3 boot.py verify
python3 boot.py build
python3 boot.py boot --check
python3 boot.py boot
```

Doctor is read-only. Missing downloads are normal before the first fetch.
Fetch obtains the pinned public inputs under `.local/`. Retain the verified
cache. Verification and builds run offline.
Use `fetch --sources-only` with `verify --sources-only` to skip archives, or
`verify --quick` on edits with sources and runtimes cached. Full verification
also checks Debian inputs and runs Platform verify and release. Its approval
remains independent. Keep the working tree unchanged during a build.

On Apple Silicon with Swift and Rosetta for Linux already installed, replace
fetch and build with the following to add isolated package checks.

```sh
python3 boot.py fetch --translated
python3 boot.py build --translated
```

The extra 8 GiB ARM Linux guest uses Rosetta, Xvfb and a locally signed
launcher. It shares no host directories and cannot establish ISO boot.
Repeat it separately with `python3 boot.py smoke --translated`.

## Build boundaries

- Validate source bytes, modes, exact contract, notices, starter, dependency
  hashes and contributor defaults. No player library or override is copied.
- Start disposable Debian cloud guests with no network, a read-only input
  archive, a temporary system snapshot and a new output file. A fixed
  build-guest date permits APT verification of the historical signed indexes
  in `builder/seed.json`. Only `builder/archives.lock` packages are mirrored.
  The player uses its normal clock.
- A private checkout or download cache can use a restrictive umask such as
  `0077`. Inside the disposable guest archive, APT can read the signed
  Debian indexes and package archives, and the packaging account can read
  the recipe and runtime inputs. The builder also normalizes image source
  modes. Host permissions, volume identities and update files stay unchanged.
- Package Universal as an ordinary user. Verify each archive before extraction
  and the inventory before and after hidden smoke. Exercise the native virtual
  helper separately. Check the native channel helper and the reviewed game
  install and update flow using synthetic sources. Only keyboard or devices
  packages can enter an image.
- Bootstrap Debian with mmdebstrap, check dependencies and collect notices.
  Fontconfig checks the installed fonts for navigation symbols and
  full-width punctuation. Droid Sans Fallback complements Noto Sans.
  Assemble SquashFS, a minimal initramfs and x86-64 GRUB into a hybrid UEFI
  image with xorriso. See the [storage decision](decision.md).

The individual `package` and `base` commands are diagnostic. Build always
uses fresh stages. Choose `build --variant keyboard` to omit the device helper.

## View, check and compare

From the Boot root substitute the path printed after `Candidate` for FOLDER.
Keep the original ISO and its neighboring files together.

```sh
python3 boot.py boot --image FOLDER
python3 boot.py boot --image FOLDER --usb --check
python3 boot.py test --image FOLDER --suite console
python3 boot.py test --image FOLDER --suite full
python3 boot.py test --image FOLDER --suite library-copy --previous BUILD_6_FOLDER
python3 boot.py rebuild --image FOLDER
python3 boot.py use FOLDER
```

Use `rebuild --translated --image FOLDER` for the optional extra checks.
A rebuild requires the original Boot revision. It preserves the first build.

The separate `library-copy` suite takes the released 3.0.2 build 6 image,
including its sidecars, in a folder under `.local/`. It creates synthetic
disks and runs the [copy upgrade](updates.md#moving-to-boot-303). Omit that
suite if you have no earlier image. For `upgrade` and `full`, `--previous`
still requires an earlier build of the same version and matching pins.
Without it, `full` lists that same-format upgrade as untested.

| Output in the build directory | What to look for |
| --- | --- |
| `TeleOS-Boot-DP1-amd64.iso` and `TeleOS-Boot-DP1-amd64.iso.sha256` | Final byte count in the manifest and complete separate SHA-256 sidecar |
| `manifest.json` and `record.json` | Inputs, revisions, versions, architecture, selected package and hashes. The embedded record excludes final output hashes |
| `packages.tsv`, `builder.tsv`, `licenses.txt` | Target packages, disposable builder packages and collected terms, including the Boot license and notice |
| `packages/previews.json`, `build.json` | Per-variant archive and inventory hashes, hidden Linux checks and stage results |
| `files.sha256` and `components.sha256` | Installed regular file contents and individual kernel, splash, initramfs, loader, firmware partition and SquashFS hashes |
| `comparison.json` in the second build | ISO equality plus changed files, components, sidecars and package fields |

The offline package guest runs the source-move and Gallery recovery tests
before packaging. Each `--boot-guest-smoke` check allows 1,080 seconds for
CPU emulation. It requires both the native channel marker and synthetic
source review. The separate translated guest still has an overall
480-second limit. Desktop checks keep their 90-second deadline.
The simulated pad opens the console Developer Log, reads an earlier release
and returns to Discover.

Assembly can succeed when a guest smoke deadline expires under emulation. Inspect `linuxSmoke`, `virtualHelper` and optional
`translatedSmoke`. See the corresponding private `builder.log` or
`translated/` logs for the last completed check. A separate passing check
does not erase a failure. Matching package lists alone do not establish byte
reproducibility. The comparison checks the ISO itself. If hashes differ,
start with changed files, then compressed filesystems and firmware metadata.
The regular-file inventory excludes timestamps, directory metadata and links.
The builder sets the five public documents at the root of the ISO to mode
`0644` so a private host umask cannot change the image or hide a notice.
This leaves host files and player libraries under their own permissions.

Each ISO boot uses fresh OVMF variables and a read-only image. Interactive
boots use the actual VM window. `--check` reads the rendered VM display
externally with QEMU and English OCR, sends keys and checks focus, normal
exit, local diagnostics and guest-requested poweroff. These checks have no
console debug port, renderer hooks, network, physical devices or player data.

| Test suite | Additional observations |
| --- | --- |
| `console` | Optical Comet Run with name editing, boost, pause, Home and Resume, then a fresh USB Home |
| `direct` | Home during a live flight after a complete visible boost cycle |
| `devices` | Explicit gamepad and rumble permission on the devices image, then keyboard play without a pad |
| `controller` | Synthetic gamepad disconnect, reconnect, consent, Developer Log, shelf toolbar, Refresh and return, mixed keyboard input, gameplay, Home, Resume and power in a separate Linux test guest |
| `panel` | Cancellation, missing radios, timed display revert, simulated audio input presence, output selection, hotplug, fallback and return to Home after setup |
| `operator` | Open settings inside Home, check the radio and console update pages, save a windowed choice and restore full screen |
| `restart` | Confirmed guest reset, second welcome and shutdown |
| `storage` | Fresh and restored sessions with writable test disks and a deliberately interrupted copy |
| `faults` | Denied library, retry and diagnostics, plus refusal of eight invalid test volumes |
| `library-copy` | Save with build 6, refuse the original in build 7, restore twice on an explicitly prepared copy, check the original digest and verify build 6 refuses the newer copy |
| `upgrade` | Save with the earlier build, restore on a copy with the newer build and try the older image against that copy |
| `updates` | [Signed console trial](updates.md) on a fresh VM library with `--update FILE`, check the running build and original pilot across three boots |
| `full` | All of the above on a devices build, with image and console upgrades when their inputs are supplied |

The controller simulation requires a complete devices build and its clean
Boot revision. A direct-kernel guest assembles a RAM-only test system
from the verified package and Debian base. Linux uinput supplies a
synthetic controller under ordinary seat permissions. The separate test
fixture never enters the ISO. Treat this result as simulated, with no
physical pad, USB transport or rumble claim.

Tests create private directories under `.local/runs/`. Read `suite.json`,
then each `test.json` for execution mode, tested image, last step, elapsed
times, disk hashes and write counters. Failed observations stay failed.
A blocked case lists the missing prerequisite. Keep a new run for each
retry. Inspect screenshots before diagnosing an OCR miss as a product bug.
The operator check waits for Sound, Display and Home before closing the
windowed console, then verifies full screen after relaunch. After a denied
library retry, the stopped frame may linger while Power opens. The test still
requires the Power menu, the shutdown confirmation and a guest shutdown.
The Portable check reads **Home music** at 2/5, changes it to 3/5 and
requires 3/5 on the restored volume. If the slash is hard to read, it
checks digits on that same Sound screen with adaptive thresholding.
If the first reading misses the pilot or a flight action, the checker
reads the same picture as a single block. One reading must show the
complete pilot name and Resume. The course must also offer Continue flight.
If a captured step shows **Save not confirmed**, the test records the
step name in `saveWarnings`. A passing Home transition only verifies the
transition. Review Save Data before accepting an older checkpoint or
transferring files. Verify saved progress with a cold Portable boot.
Run only one guest at a time for timing-sensitive evidence. Tests on Apple
Silicon can take minutes per boot and much longer for a clean build.

## System controls

Press Escape at **Ready to play** to stop the six-second countdown.
Use arrows, Enter, Escape, a pointer or supported D-pad, A and B buttons.
The Boot panel reads joystick events only while open. A wired keyboard
or USB pad can start wireless setup. Selecting **Play with gamepads**
and accepting rumble starts Universal with `--gamepads` for that session.
A keyboard stays available. Universal owns controller ordering, profiles,
reserved Home and Menu+View, and game vibration.

Boot uses a static splash. In Universal choose **Settings → Accessibility →
Reduce motion**. F11 switches window mode. New Boot libraries start full
screen. Existing choices under **Settings → Display** take precedence.
Keyboard and pointer package reviews still require a normal window. Quit
with Ctrl+Q to return to the panel before shutdown or restart. Sleep
is unavailable. See the [playtest](../README.md#play).

The active unprivileged X11 session uses Openbox and the normal OS
policies for setup. Boot exposes
no system operations to cartridges. Open **System settings** before
launch, after a clean quit or under **Settings → System** on Home. When
opened inside the console, Back returns to the same menu and power actions
stay at Boot. Device credentials stay outside the application.

- **Network** shows wired status. Scan for open or supported personal
  Wi-Fi, use masked typing or the on-screen keyboard, cancel, retry,
  disconnect or forget. Profiles are memory-only. Skip unsupported networks.
- **Bluetooth** has 20-second discovery and a 50-second pairing timeout.
  Confirm requested codes, cancel, connect, disconnect or forget. Pairings
  last for the session, independently of SDL controller order.
- **Display** prefers supported 1080p on TVs and respects the requested
  VM size. Untouched previews revert after 15 seconds. Recheck after
  changing cables.
- **Sound** controls PipeWire outputs, HDMI profiles, volume and mute.
  Input presence is enumerated without capture. Bluetooth output alone
  gives no evidence of microphone support.
- **TeleOS updates** shows the ISO and selected build. Review a compatible
  signed update or select the ISO again. See [updates and recovery](updates.md).

**Session details** shows storage, swap, last window state and a short
failure category. After a failure choose **Retry with keyboard** or
**Power**. Under TCG let transitions settle. For **Pause timed out**,
reopen the console, check the last confirmed save and pause with Escape
before Home. Physical input, radio, display and native GPU results
require hardware testing. A working Comet Run canvas provides no
WebGL 2 or frame-rate result. Legacy BIOS, Secure Boot, other CPU
architectures and an installer are outside this preview.

## Experimental VM storage

With a clean source tree and cached inputs, use previously unused names.
All media commands operate on project-local regular files. They do not
accept device paths. These unencrypted test volumes are only for synthetic
data. Keep the guest running until shutdown finishes.

```sh
python3 boot.py media trial
python3 boot.py boot --portable trial
python3 boot.py snapshot trial before-upgrade
python3 boot.py boot --usb --portable trial
```

During the first session change **Home music** and create a Comet Run pilot.
Play, save and exit cleanly. Check both the setting and **Continue flight**
on the second boot. The ISO is read-only. Without `--portable`, all player
writes go to RAM and disappear at poweroff. The normal VM has no extra disk.
The automated storage tests add three writable unrelated synthetic disks
to both modes to look for accidental activity.

Portable mode requires an explicit VM firmware request, a matching unique
virtio device, ext4 UUID, ownership, marker, clean filesystem, compatible
versions, original library binding and space. Inspection is read-only before
use. A rejected disk can be left alone by shutting down or continuing in
Try. Do not repair a rejected original, change its marker or roll it back
in place. The limit for this experiment is a 384 MiB test volume.

Test disks live under `.local/volumes/NAME/` on the host. Keep the entire
directory together and use the snapshot command while the VM is off.
The stable guest mount is `/home/player/Library`. Only the approved library,
catalog and transfer area travel. The OS overlay, machine credentials,
Bluetooth pairings and the rest of the home directory are temporary.

| Relative to the guest mount | Contents |
| --- | --- |
| `config/TeleOS Universal Preview/console-v1` | `state.json`, `games/`, `MyCartridges/`, `MyControllers/`, `MyPhotos/` and `MyShops/` |
| `data/TeleOS Universal/Progress-v1/<binding>/progress.sqlite` | Separate Universal Saves catalog under XDG_DATA_HOME |
| `Transfers/` | User-selected exports and imports, optional signed updates and a separate selection per base inventory |

Moving only game files loses the original library binding. Use a powered-off
snapshot for an upgrade. For transfers follow [Universal's save guide](https://github.com/someone-in-texas/TeleOS-Universal/blob/e75cb0478c695eb25700dbf858decf135e8e0505/docs/save-data.md).
In a normal window close the game, export a synthetic save, move only the
complete `.teleos-save` via an isolated test copy, and review **Import Saves**
on a matching desktop preview. Verify that reimport detects a duplicate.
Play and re-export the same pilot. On Boot, review the destination slot and
update the existing pilot. Verify the former checkpoint in **Save History**
and restore as a copy to an empty slot. Never transplant a live database,
an entire home, or the host's real library.

## Change a pin or recover

Run `python3 boot.py compare-pin FULL_UNIVERSAL_SHA` for a read-only lock
comparison. It fetches that public tree and the Platform tree selected by
its contract. Review source changes, notices, controller helpers, storage
and any migration rules before executing a new revision. Change
`sources.lock.json` deliberately in a dedicated commit. Update the matching
version, Universal build and Boot build. Never select a second Platform pin.

The `libraryBaseline` identifies the Universal revision that established
the Portable data format. Build 7 runs Universal 101 with marker 100. Build 6 ran
Universal 99 with marker 98. The save reader and profile bootstrap are
unchanged. New source decisions and receipt recovery require the new
reader. Only `snapshot --upgrade-from-6` requests a one-way change from
6/98 to 7/100 on a new copy. The host checks its name, UUID and full disk
digest. The guest checks the old marker, UUID, binding and filesystem
before writing the new marker. An ordinary snapshot carries no request. Verification compares protected storage, saves, package,
runtime and contract files with that public baseline. Review compatibility
separately when changing source pins. A new console build alone is no reason
to change the marker. If those files change, stop and review migration and
recovery before accepting a new baseline. Test upgrades on a snapshot.

Review the [evidence mapping](decision.md), run full verification, build and
boot fresh images, and compare a clean rebuild. Changes to desktop products
have their own gates. Boot tests grant no upstream release credit.

Keep an earlier reviewed build and its powered-off volume snapshot. Verify
a rollback as a temporary guest first. Use the matching snapshot for
portable trials. The following commands never select a newer store for
the earlier image.

```sh
python3 boot.py boot --image OLDER_FOLDER --check
python3 boot.py use OLDER_FOLDER
python3 boot.py snapshot before-upgrade rollback-copy
python3 boot.py boot --portable rollback-copy
```

For a source rollback, use the corresponding committed lock in a separate
clean checkout. Preserve the working tree. To remove just one finished
graphical test, use `python3 boot.py clean --run CHECK_DIRECTORY_BASENAME`
with its name from `.local/runs/`. This operation rejects builds and volumes.
Keep private logs and evidence out of Git.

## Optional manual checks

The [workflow](../.github/workflows/manual.yml) has no automatic trigger.
The reviewed default branch is the only eligible ref. The default checks
the public source pins, Platform and Boot tests without building an image.
The optional build requires existing KVM access and working space. It
installs only runner prerequisites before checkout, runs the project as
a regular user, checks the image and requires passing Linux package checks.
Only the explicit keep-ISO choice stages the allowlisted outputs for one
day. Treat those files and job logs as public. This developer preview
ships as source, so leave that option off. No test disks or caches are
uploaded. Validate locally with
`actionlint .github/workflows/manual.yml` and the Boot tests. A local
validation gives no evidence of runner capacity, cost or remote success.
