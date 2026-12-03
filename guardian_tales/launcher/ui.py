# SPDX-License-Identifier: Apache-2.0
"""Portable Windows setup and session control."""

import json
import os
import queue
import sys
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from guardian_tales.content.content_pack import check
from guardian_tales.launcher.session import DEFAULT_CLI, Session, install_apks, instances
from guardian_tales.launcher.setup import content_status, import_account, install_content
from guardian_tales.runtime.state_lock import StateLock

BG, CARD, EDGE = "#101923", "#1a2836", "#324555"
FG, MUTED, ACCENT, GOLD = "#edf3fa", "#abbccb", "#8dcfd4", "#ffd384"
HOST = "Server only"
FONT = "Segoe UI"


class Launcher:
    def __init__(self, root, profile):
        self.root = root
        self.session = Session(profile)
        self.settings_path = profile / "launcher.json"
        self.settings = (
            json.loads(self.settings_path.read_text()) if self.settings_path.exists() else {}
        )
        self.cli = Path(self.settings.get("cli", DEFAULT_CLI))
        self.choices = {HOST: None}
        self.events = queue.Queue()
        self.busy = False
        self.closing = False
        self.actions = []
        root.title("Guardian Tales · Local launcher")
        root.configure(bg=BG)
        root.geometry("800x640")
        root.minsize(720, 595)
        pad = tk.Frame(root, bg=BG, padx=26, pady=18)
        pad.pack(fill="both", expand=True)
        self.text(pad, "Guardian Tales", 24, FG, True).pack(anchor="w")
        self.text(pad, "Local launcher  /  Windows preview", 10, ACCENT).pack(
            anchor="w", pady=(0, 15)
        )
        self.rows = tk.Frame(pad, bg=CARD, padx=16, pady=12)
        self.rows.pack(fill="x")
        top = tk.Frame(self.rows, bg=CARD)
        top.pack(fill="x")
        self.text(top, "Installation", 15, FG, True).pack(side="left")
        self.button(top, "Choose Drive folder", self.drive).pack(side="right")
        self.pack_state = tk.StringVar()
        self.save_state = tk.StringVar()
        self.content_button = self.row(
            "Game content", self.pack_state, "Select manifest", self.pick_content
        )
        self.save_button = self.row(
            "Local account", self.save_state, "Select save ZIP", self.pick_save
        )
        self.group = tk.Frame(pad, bg=CARD, padx=16, pady=12)
        self.group.pack(fill="x", pady=(10, 0))
        self.text(self.group, "Play session", 15, FG, True).pack(anchor="w")
        selectors = tk.Frame(self.group, bg=CARD)
        selectors.pack(fill="x", pady=(8, 8))
        self.target = tk.StringVar(value=HOST)
        self.combo = ttk.Combobox(
            selectors,
            state="readonly",
            textvariable=self.target,
            width=34,
            font=(FONT, 11),
            values=[HOST],
        )
        self.combo.pack(side="left", fill="x", expand=True)
        self.combo.bind("<<ComboboxSelected>>", self.select_target)
        self.button(selectors, "Refresh MuMu", self.detect).pack(side="left", padx=(6, 0))
        self.button(selectors, "Locate MuMu", self.pick_cli).pack(side="left", padx=(6, 0))
        self.message = tk.StringVar(value="Select your Drive files to prepare a local session.")
        self.banner = tk.Label(
            self.group,
            textvariable=self.message,
            bg=CARD,
            fg=ACCENT,
            font=(FONT, 10),
            anchor="w",
            justify="left",
            wraplength=650,
        )
        self.banner.pack(fill="x", pady=(2, 8))
        bar = tk.Frame(self.group, bg=CARD)
        bar.pack(fill="x")
        self.start_button = self.button(bar, "Start local session", self.start, primary=True)
        self.start_button.pack(side="left")
        self.open_button = self.button(bar, "Open web panel", self.open_panel)
        self.open_button.pack(side="left", padx=8)
        self.stop_button = self.button(bar, "Stop session", self.stop)
        self.stop_button.pack(side="left")
        self.progress = ttk.Progressbar(pad, mode="indeterminate")
        self.progress.pack(fill="x", pady=(12, 8))
        tools = tk.Frame(pad, bg=BG)
        tools.pack(fill="x")
        self.verify_button = self.button(tools, "Verify content", self.verify)
        self.verify_button.pack(side="left")
        self.apk = self.button(tools, "Install APK files", self.apks)
        self.apk.pack(side="left", padx=6)
        self.recover = self.button(tools, "Restore MuMu", self.restore)
        self.recover.pack(side="left")
        self.button(tools, "Open data folder", lambda: os.startfile(profile)).pack(side="right")
        self.text(pad, str(profile), 9, MUTED).pack(anchor="w", pady=(7, 0))
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(100, self.poll)
        self.render()
        root.after(200, self.detect)

    def text(self, parent, value, size, color, bold=False):
        return tk.Label(
            parent,
            text=value,
            bg=parent["bg"],
            fg=color,
            anchor="w",
            font=(FONT, size, "bold" if bold else "normal"),
        )

    def button(self, parent, label, action, primary=False):
        btn = tk.Button(
            parent,
            text=label,
            command=action,
            bg=GOLD if primary else EDGE,
            fg=BG if primary else FG,
            activebackground=ACCENT,
            activeforeground=BG,
            disabledforeground="#7b8691",
            relief="flat",
            borderwidth=0,
            padx=10,
            pady=6,
            font=(FONT, 10, "bold" if primary else "normal"),
            cursor="hand2",
        )
        self.actions.append(btn)
        return btn

    def row(self, title, var, label, action):
        row = tk.Frame(self.rows, bg=CARD)
        row.pack(fill="x", pady=(8, 0))
        self.text(row, title, 11, FG, True).pack(side="left")
        tk.Label(row, textvariable=var, font=(FONT, 10), bg=CARD, fg=MUTED).pack(
            side="left", padx=12
        )
        button = self.button(row, label, action)
        button.pack(side="right")
        return button

    def selection(self):
        return self.choices.get(self.target.get())

    def remember(self):
        path = self.settings_path.with_suffix(".tmp")
        path.write_text(json.dumps(self.settings), encoding="utf-8")
        path.replace(self.settings_path)

    def select_target(self, event=None):
        self.settings["target"] = self.target.get()
        self.remember()
        self.render()

    def render(self):
        try:
            content = content_status(self.session.content)
        except (OSError, ValueError, KeyError):
            content = None
            self.pack_state.set("Incomplete installation")
        else:
            self.pack_state.set(content or "Waiting for content")
        saved = (self.session.state / "server.sqlite3").is_file()
        self.save_state.set("Working copy ready" if saved else "Waiting for a save")
        running = bool(self.session.workers)
        for widget in self.actions:
            widget["state"] = "disabled" if self.busy or running else "normal"
        if self.session.content.exists():
            self.content_button["state"] = "disabled"
        if self.session.state.exists():
            self.save_button["state"] = "disabled"
        self.combo["state"] = "disabled" if self.busy or running else "readonly"
        self.start_button["state"] = (
            "normal" if content and saved and not running and not self.busy else "disabled"
        )
        self.open_button["state"] = (
            "normal" if self.session.panel_port and not self.busy else "disabled"
        )
        self.stop_button["state"] = "normal" if running and not self.busy else "disabled"
        self.verify_button["state"] = (
            "normal"
            if self.session.content.exists() and not running and not self.busy
            else "disabled"
        )
        self.apk["state"] = (
            "normal" if self.selection() and not running and not self.busy else "disabled"
        )
        self.recover["state"] = (
            "normal"
            if self.selection()
            and self.session.bridge_record().get("active")
            and not self.busy
            and not running
            else "disabled"
        )

    def report(self, text):
        self.events.put(("status", text))

    def task(self, status, function, done=None):
        if self.busy:
            return
        self.busy = True
        self.message.set(status)
        self.progress.start(12)
        self.render()

        def execute():
            try:
                result = function()
                self.events.put(("done", (done, result)))
            except Exception as error:
                self.events.put(("error", str(error)))

        threading.Thread(target=execute, daemon=True).start()

    def poll(self):
        while not self.events.empty():
            kind, value = self.events.get()
            if kind == "status":
                self.message.set(value)
                continue
            self.busy = False
            self.progress.stop()
            if kind == "error":
                self.closing = False
                self.message.set(value)
                messagebox.showerror("Local launcher", value, parent=self.root)
            else:
                callback, result = value
                if callback:
                    callback(result)
                elif result:
                    self.message.set(result)
            if self.closing and not self.session.workers:
                self.root.destroy()
                return
            self.render()
        if self.session.panel_port and not self.busy:
            try:
                self.session.ensure_alive()
            except RuntimeError as error:
                reason = str(error)
                self.task(
                    "Closing the remaining services…",
                    self.session.stop,
                    lambda _: self.message.set(reason),
                )
        self.root.after(200, self.poll)

    def pick_content(self):
        path = filedialog.askopenfilename(
            title="Select the Drive content manifest",
            filetypes=[("Content manifest", "content-manifest.json")],
        )
        if path:
            self.task(
                "Importing and checking the content pack. This may take several minutes…",
                lambda: install_content(path, self.session.content),
                lambda _: self.message.set("Content verified."),
            )

    def pick_save(self):
        path = filedialog.askopenfilename(
            title="Select the account backup", filetypes=[("Save archive", "*.zip")]
        )
        if path:
            self.task(
                "Verifying and importing the account…",
                lambda: import_account(path, self.session.state),
                lambda _: self.message.set("Account imported into the preview."),
            )

    def drive(self):
        folder = filedialog.askdirectory(title="Select the downloaded Drive folder")
        if not folder:
            return
        folder = Path(folder)

        def discover():
            manifests, saves = [], []
            for directory, subdirs, names in os.walk(folder):
                subdirs[:] = [
                    s
                    for s in subdirs
                    if s not in ("AssetBundles", "resources", "reference", "Player data")
                ]
                if len(Path(directory).relative_to(folder).parts) >= 4:
                    subdirs.clear()
                for name in names:
                    if name == "content-manifest.json":
                        manifests.append(Path(directory) / name)
                    elif name.lower().startswith(
                        "guardian-tales-save-import-"
                    ) and name.lower().endswith(".zip"):
                        saves.append(Path(directory) / name)
            return manifests, saves

        def choose(found):
            manifests, saves = found

            def pick(candidates, pattern, title):
                if len(candidates) == 1:
                    return candidates[0]
                return filedialog.askopenfilename(
                    initialdir=folder, title=title, filetypes=[(title, pattern)]
                )

            manifest = (
                None
                if self.session.content.exists()
                else pick(manifests, "content-manifest.json", "Select the content manifest")
            )
            save = (
                None
                if self.session.state.exists()
                else pick(saves, "*.zip", "Select the save to import")
            )

            def prepare():
                if manifest:
                    self.report("Importing resources and checking their hashes…")
                    install_content(manifest, self.session.content)
                if save:
                    self.report("Checking account integrity…")
                    import_account(save, self.session.state)
                return "Files checked. See installation status above."

            self.task("Preparing the selected files…", prepare)

        self.task("Looking for your Drive files…", discover, choose)

    def verify(self):
        self.task(
            "Verifying resource hashes…",
            lambda: check(self.session.content),
            lambda result: self.message.set(
                f"Verified {result['resource_files']:,} resources and {result['reference_files']} references."
            ),
        )

    def detect(self):
        def found(rows):
            self.choices = {
                HOST: None,
                **{f"MuMu {index} · {name}": (index, name) for index, name in rows},
            }
            self.combo["values"] = list(self.choices)
            preferred = self.settings.get("target", HOST)
            self.target.set(preferred if preferred in self.choices else HOST)
            self.message.set(
                "Server only uses separate preview ports."
                if self.target.get() == HOST
                else "Open the selected instance at its Android home screen."
            )

        self.task("Finding dedicated MuMu instances…", lambda: instances(self.cli), found)

    def pick_cli(self):
        path = filedialog.askopenfilename(
            title="Locate MuMu's instance tool", filetypes=[("MuMu CLI", "mumu-cli.exe")]
        )
        if path:
            self.cli = Path(path)
            self.settings["cli"] = path
            self.remember()
            self.detect()

    def apks(self):
        target = self.selection()
        paths = filedialog.askopenfilenames(
            title="Select one APKS archive or the base APK and its splits",
            filetypes=[("Android game packages", ("*.apks", "*.apk"))],
        )
        if paths and messagebox.askyesno(
            "Install game", f"Install the selected game package in {target[1]}?"
        ):
            self.task("Installing game files…", lambda: install_apks(self.cli, target, paths))

    def restore(self):
        target = self.selection()
        if messagebox.askyesno(
            "Restore MuMu", f"Restore the interrupted preview session on {target[1]}?"
        ):
            self.task(
                "Restoring MuMu…",
                lambda: self.session.restore(self.cli, target),
                lambda _: self.message.set("Instance restored."),
            )

    def start(self):
        target = self.selection()
        if target and self.settings.get("confirmed") != list(target):
            if not messagebox.askokcancel(
                "Connect dedicated instance",
                f"Connect {target[1]} to this preview? Keep the game closed until ready. The project's bridge temporarily changes this instance's routing and certificate trust and restores them on Stop.",
            ):
                return
            self.settings["confirmed"] = list(target)
            self.remember()
        text = (
            "Ready. Open Guardian Tales in MuMu."
            if target
            else "Server ready. Open the web panel to explore the preview."
        )
        self.task(
            "Starting…",
            lambda: self.session.start(self.cli, target, self.report),
            lambda _: self.message.set(text),
        )

    def open_panel(self):
        if self.session.panel_port:
            webbrowser.open(f"http://127.0.0.1:{self.session.panel_port}/")

    def stop(self):
        self.task(
            "Stopping local services…",
            self.session.stop,
            lambda _: self.message.set("Session stopped."),
        )

    def close(self):
        if self.busy:
            self.message.set("Please wait for the current operation to finish before closing.")
        elif self.session.workers:
            self.closing = True
            self.stop()
        else:
            self.root.destroy()


def main():
    portable = Path(sys.executable).resolve().parent
    if (portable.parent / "Launcher.exe").is_file():
        home = portable.parent / "Player data"
    else:
        home = Path(os.environ["LOCALAPPDATA"]) / "Guardian Tales Launcher Preview"
    root = tk.Tk()
    try:
        home.mkdir(parents=True, exist_ok=True)
        with StateLock(home, filename=".launcher.lock"):
            Launcher(root, home)
            root.mainloop()
    except Exception as error:
        messagebox.showerror("Local launcher", str(error), parent=root)
        root.destroy()


if __name__ == "__main__":
    main()
