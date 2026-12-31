# TeleOS updates on Boot

The ISO always contains a complete console and an operating system. Keep
the ISO and its manifest. A compatible console update can be tried without
rewriting them. Game Gallery updates follow the normal Universal review
path. No Boot action publishes or selects a release for desktop users.

## Moving to Boot 3.0.3

Use a new ISO for this release. It includes a new library reader, cached
catalog history and a different set of application files. The signed
console updater for 3.0.2 cannot install these changes. An earlier
**Use ISO version** command always returns to the console on that image.

For the experimental VM volume, shut down the build 6 guest cleanly.
Keep that image and its original test volume together. Build 7 will refuse
an unchanged build 6 volume. If you see **Use build 6 or upgrade a copy**,
choose **Power** and shut down. To try your synthetic data in the new
preview, use the build 7 tools and an unused copy name. Here `trial` is the
old volume, `trial-303` is a new copy and `FOLDER` holds the new ISO.

```sh
python3 boot.py snapshot trial trial-303 --upgrade-from-6
python3 boot.py boot --image FOLDER --portable trial-303
```

The request applies only to that exact copy on its first writable boot.
The guest checks the volume and its save catalog before updating the
compatibility marker on the copy. Shut down after checking the library.
Start the same copy again and confirm that settings and progress persist.
This grants no game permissions and makes no shop decisions for you.

For rollback, use the original volume with its original ISO. Build 6
cannot read the new source decisions. If the copy is rejected, keep it
for inspection and start again from the powered-off original. Never edit
a marker by hand. For a fresh volume, follow [VM storage](development.md#experimental-vm-storage).
This preview does not rewrite dedicated hardware or provide a firmware updater.

## Player controls

Open **System settings** from Boot, or choose **Settings → System → System
settings** on Home. Escape or B returns to the previous screen. In
**TeleOS updates** compare the ISO console, the currently running build
when opened on Home, and the choice for the next start.

1. On a configured image, choose **Check for updates**. Online checks are
   manual. A signed test file on an experimental volume can also appear as
   **Review local update**. A plain build has no key or online service.
2. Read the verified version, build and size. Cancel is initially selected.
   Choose **Install for next launch** to stage the exact reviewed download.
   The current game and console keep running.
3. Save and close games, quit TeleOS, then launch it again from Boot.
   Check the running build and your library. Leave the guest powered on
   if you are using Try.
4. To revert, choose **Use ISO version** and confirm. Reopen TeleOS. This
   works offline from the Boot panel even if Home cannot start. You can
   explicitly retry the last download if it still verifies. If the stored
   file is missing or damaged, check again and review the same signed
   release to repair it.

**Try** keeps everything in RAM until shutdown or restart. **Portable** is
an unencrypted test feature for explicitly selected VM volumes. Take a
[powered-off snapshot](development.md#experimental-vm-storage) before
experiments. Keep previous copies. The updater never restores an older
library. Reverting the console also leaves installed games, their versions,
receipts and the separate Universal Saves catalog in place. No persistence
on physical hardware is provisioned by this preview.

### Trusted games

- Use `python3 boot.py boot --network` to give the interactive VM an
  outbound user-mode network. No inbound forwarding or physical radio
  is configured. A regular boot, automated tests and builders stay offline.
- Boot starts Universal with `--managed-installs`. It still uses the
  bundled starter offline. To add device support, choose **Play with
  gamepads** on a devices build and confirm the session permission.
- In Discover, open a trusted shop such as the bundled Game Gallery.
  Press Up on the first shelf for **Shop options**, then use Left, Right
  and A. Down or B returns to the same game. X toggles the wishlist heart.
  Y opens Refresh. The shelf shows the version of the catalog in use.
  You can review a single check with the controller in a trusted shop.
  Daily checks still need desktop approval. With daily checks enabled and
  the same approved sources, a new TeleOS version can check the shop once
  before the daily interval expires. This does not install an update.
- On an eligible free game choose **Check Preview…** when needed.
  Review the source. Release all
  controls, press Right, release and confirm with A on the original pad.
  Review **Install…** or **Update…** with a separate confirmation. Back
  cancels. A changed selection, lost focus or disconnected pad invalidates
  the request. No renderer message grants consent.
- Keyboard and pointer reviews need a window. Use F11 before **Review
  Installation…**. New shop trust and noneligible operations keep the
  normal desktop restrictions. Game Internet access is a separate decision.

### Review a game that moved

Refresh the original shop online. **Manage Shops → Sources** also shows
pending moves. For example, the included Game Gallery 1.2.8 explains the
move of Comet Run from a folder to a standalone repository. Leave the
subscription in place. Reconnecting can restore missing catalog files.
Other listings stay available while you decide.

1. Choose **Review New Source**. Check both repositories, folders, verified
   owners, versions, network access and the shop’s explanation. A trusted
   shop with the same verified owner can offer this in full screen. Use X
   for full details, B to cancel, or Right then A to accept with that pad.
2. If ownership changed or the shop lacks trust, press F11 and use the
   normal window with a keyboard or mouse. You choose whether to open the
   GitHub links. Acknowledge the details to continue. Individual version
   approvals and a preview check cannot accept a move.
3. The listing changes first. Your installed game remains playable on its
   original channel. **Change Update Source** appears for eligible games
   previously installed from that shop. Review the newer version separately
   to replace the game and redirect future updates. Independent installs,
   local edits and the bundled starter are separate.

Shop decisions use the same storage as the library. **Try** forgets changes
on poweroff. Follow the game’s instructions for compatible saves and keep
the original files. A game ID alone cannot establish save compatibility.

## What a signed console package can change

The ISO records a public Ed25519 key and optional fixed HTTPS URL. The
private key never enters a build. The online endpoint must return the
exact signed file with a Content-Length, no redirects or content coding.
Serve HTTP 204 for no update. No parameters, account, player data or
alternate URLs are accepted. The same key verifies a local file.
Use separate signing authority from game shops and desktop distribution.

- The unsigned `console.payload` contains the Boot domain and canonical
  JSON. Append a 64-byte Ed25519 signature over the entire payload. Total
  size is at most 8 MiB. Verification uses the image’s OpenSSL before
  parsing the release. A newer build and a nondecreasing numeric release
  version are required. The latest selection also records a local high
  water mark while using the ISO. The volume itself is unencrypted and
  cannot provide tamper-proof rollback protection.
- The base is an exact Linux x64 preview inventory. The signed target binds
  a commit, build, version, controller variant and full output inventory to
  that base and `console-v1`. Only existing, nonexecutable console source and
  UI files may change. The storage module is excluded. The verifier
  regenerates package metadata, build hashes and inventory, then compares
  the target digest. Distribute cumulative packages against each supported
  base. Never chain patches on player data.
- An update is trusted application code running with the player’s rights.
  The signing reviewer must verify compatibility with saves, settings,
  shop receipts, controllers, game APIs, sandboxing and rollback to the
  bundled console. File checks alone cannot guarantee behavioral compatibility.
  A new runtime, native helper, driver, library migration, key replacement or
  changed file layout requires a new ISO in this format.
- The player stores verified bytes and an atomic selection in
  `Transfers/.teleos-console-<base inventory>/`. A separate selection is
  used for a different base. A new file is synced before switching the
  selection. Low space, an invalid signature, a changed inventory or an
  interrupted transfer never authorizes new code. The library mount keeps
  `nodev,nosuid,noexec`.
- Before each updated launch the supervisor marks the selection as
  starting. It rechecks the signature, copies the ISO tree into a private
  volatile directory and verifies every output member. Only the ordinary
  unprivileged console runs. Once the console’s own visible window survives
  startup the selection becomes active. A failed startup gets one attempt
  with the ISO. An interrupted trial leaves the ISO as next default. A
  later failure returns to the existing recovery panel. A new player
  choice during the session takes precedence over the supervisor.

## Maintainer rehearsal

Use a disposable signing identity for a local test. Keep private material
away from the project, guests, artifacts and logs. Use only reviewed
commits, including changes made since the base. Run the full checks for
both packages. Building, checking or signing a test fixture never makes
it an approved release.

1. Export the Ed25519 **public** key in SubjectPublicKeyInfo DER, encode it
   with standard Base64, and supply that text as `publicKey`. Create
   `.local/policy.json` containing exactly the fields below. Replace the
   placeholder. Keep `url` null for local rehearsal. For an online build
   set it to one approved absolute HTTPS path with no query or fragment.
   The public fields appear in the embedded record and in rebuilds.
2. Build the base image. Use a reviewed cached Universal checkout with a
   higher console build for the second package. `compare-pin` can fetch a
   **public** candidate for review. Do not query a public server for an
   unpublished revision. Substitute the printed directories and full
   commit ID in the commands.
3. Inspect the exact application changes, both manifests, smoke results
   and `review.json` before signing. Compare the payload digest with an
   independent preparation. Sign `console.payload` externally using
   Ed25519 over those exact bytes. Append the binary signature to the
   unmodified file and call the result `TeleOS-Boot.tbu`. Keep it in a
   direct private folder under `.local/`.
4. Run the offline update test with OpenSSL 3 or later on the host PATH.
   This creates a fresh test disk, checks a synthetic saved flight on the
   updated console and reopens it on the original console. A complete
   `full` suite also accepts `--update FILE` and `--previous FOLDER`.

```json
{
  "format": 1,
  "publicKey": "REPLACE_WITH_BASE64_PUBLIC_KEY",
  "url": null
}
```

```sh
python3 boot.py build --update-policy .local/policy.json
python3 boot.py package --for-update REVIEWED_UNIVERSAL_SHA
python3 boot.py prepare-update --image ISO_FOLDER --packages PACKAGE_FOLDER
```

After independent review and signing, use the completed file.

```sh
python3 boot.py test --image ISO_FOLDER --suite updates --update .local/trial/TeleOS-Boot.tbu
python3 boot.py media demo --update .local/trial/TeleOS-Boot.tbu
python3 boot.py boot --image ISO_FOLDER --portable demo
```

The experimental `media` command copies a proposed file into the inbox
on a **new** VM volume. The copy grants no trust. Boot still requires
signature verification and review. Replace operating system images manually
using [the recovery procedure](development.md#change-a-pin-or-recover).
No key, credential, signal to other editions or hosted feed is created by
the build tools.
