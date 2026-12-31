"""Controller and keyboard access to the Boot console updater."""
import json
import queue
import threading

from console import APP, HOME, STATUS
from console_release import Incompatible, version
from updates import Store, ERRORS


class UpdatePanel:
    def console_updates(self):
        self.cleanup()
        try:
            store = Store.session(APP, HOME)
            selected = store.current()
        except ERRORS:
            self.show("Update data unavailable", "TeleOS will use the ISO if it cannot verify a selection. "
                      "Keep your data volume and check its available space.",
                      [("Go back", self.settings)], self.settings)
            return
        details = ["ISO console    " + store.iso]
        actions = []
        if self.page == "settings":
            current = store.iso
            try:
                info = json.loads(STATUS.read_bytes())
                if "version" in info and type(info["build"]) is int and version(info["version"]):
                    current = f"{info['version']} · build {info['build']}"
            except ERRORS:
                pass
            details.append("Running         " + current)
        if selected:
            if selected.choice in ("pending", "active"):
                details.append("Next start      " + selected.label)
                actions.append(("Use ISO version", lambda: self.switch(store, selected, "iso")))
            else:
                if selected.choice == "starting":
                    details.append("Startup was interrupted. Using the ISO.")
                else:
                    details.append("Next start      ISO version")
                actions.append(("Use downloaded version", lambda: self.switch(store, selected, "pending")))
        if store.channel and store.channel["url"]:
            actions.append(("Check for updates", lambda: self.lookup(store)))
        else:
            details.append("Online updates are off for this preview.")
        if store.channel and store.inbox.is_file():
            actions.append(("Review local update", lambda: self.lookup(store, local=True)))
        if self.temporary:
            details.append("Updates clear at shutdown or restart.")
        actions.append(("Go back", self.settings))
        self.show("TeleOS updates", "\n".join(details), actions, self.settings)

    def update_result(self, title, message):
        self.show(title, message, [("TeleOS updates", self.console_updates)], self.console_updates)

    def lookup(self, store, local=False):
        if getattr(self, "checking", None) and self.checking.is_alive():
            self.update_result("Check in progress", "The previous check is finishing. Try again shortly.")
            return
        replies = queue.Queue()

        def worker():
            try:
                replies.put(("verified", store.check(local)))
            except Incompatible:
                replies.put(("incompatible", None))
            except ERRORS:
                replies.put(("unavailable", None))

        def complete():
            if replies.empty():
                return True
            status, offer = replies.get_nowait()
            if status == "incompatible":
                self.update_result("Update rejected", "The update could not be verified for this ISO. "
                                   "Check the release or use a newer ISO. Your selection is unchanged.")
            elif status == "unavailable":
                self.update_result("Check unavailable", "Check your connection or local update and try again. "
                                   "Your selection is unchanged.")
            elif offer is None:
                self.update_result("No newer update", "No newer console update is available for this ISO.")
            else:
                selected, raw = offer
                size = max(1, (len(raw) + 1023) // 1024)
                note = ("This update clears at shutdown or restart." if self.temporary else
                        "This update stays on your portable volume.")
                self.show("Install TeleOS?", f"{selected.label}    •    {size} KiB verified\n{note}\n"
                          "The next launch will try this version. You can return to the ISO at any time.",
                          [("Cancel", self.console_updates),
                           ("Install for next launch", lambda: self.apply_update(lambda: store.install(offer)))],
                          self.console_updates)
            return False

        # Only read in the worker. Leaving the page invalidates the generation
        # of this timer, so a late response can never offer or install anything.
        self.show("Checking update", "Verifying a console update for this ISO.",
                  [("Cancel", self.console_updates)], self.console_updates)
        self.checking = threading.Thread(target=worker, daemon=True)
        self.checking.start()
        self.later(.15, complete)

    def switch(self, store, selected, choice):
        iso = choice == "iso"
        target = store.iso if iso else selected.label
        self.show("Use ISO version?" if iso else "Use downloaded version?",
                  f"Next launch    {target}\nYour games, saves and settings will stay in place.",
                  [("Cancel", self.console_updates),
                   ("Use this version", lambda: self.apply_update(lambda: store.choose(selected, choice)))],
                  self.console_updates)

    def apply_update(self, apply):
        try:
            selected = apply()
        except ERRORS:
            self.update_result("Selection unavailable", "Check available space and the update file. "
                               "Review the selected version before you reopen TeleOS.")
            return
        what = "The ISO version" if selected.choice == "iso" else selected.label
        how = ("Quit TeleOS from Home, then reopen it from Boot." if self.page == "settings" else
               "Go back and open TeleOS.")
        self.update_result("Ready for next launch", f"{what} will start next.\n{how}")
