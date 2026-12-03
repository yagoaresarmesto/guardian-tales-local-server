# SPDX-License-Identifier: Apache-2.0
"""Portable Windows setup and session control."""

import json
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from guardian_tales.content.content_pack import check
from guardian_tales.launcher import updates
from guardian_tales.launcher.session import (
    DEFAULT_CLI,
    Session,
    SessionIssue,
    install_apks,
    instances,
)
from guardian_tales.launcher.setup import (
    content_pending,
    content_status,
    import_account,
    install_content,
    retry_content,
)
from guardian_tales.launcher.skyline import Skyline, island_image
from guardian_tales.runtime.state_lock import StateLock

BG, BAR, CARD, EDGE = "#101727", "#151f30", "#202d41", "#304158"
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
        self.restart = False
        self.package = Path(sys.executable).resolve().parent.parent
        self.actions = []
        self.art_requested = False
        self.pack_state = tk.StringVar()
        self.save_state = tk.StringVar()
        self.message = tk.StringVar(value="Choose your Drive folder to set up this profile.")
        root.title("Guardian Tales · Local launcher")
        root.configure(bg=BG)
        self.style()
        self.sky = Skyline(root, FONT)
        self.sky.pack(fill="x")

        footer = tk.Frame(root, bg=BAR, padx=22, pady=9)
        footer.pack(side="bottom", fill="x")
        folder = self.button(
            footer, "Open data folder", lambda: os.startfile(profile), style="Link"
        )
        folder.pack(side="right", padx=(12, 0))
        if (self.package / updates.STAMP).is_file() and (self.package / "Launcher.exe").is_file():
            self.button(footer, "Check for updates", self.check_updates, style="Link").pack(
                side="right"
            )
        self.feedback = tk.Label(
            footer,
            textvariable=self.message,
            bg=BAR,
            fg=MUTED,
            font=(FONT, 10),
            justify="left",
            anchor="w",
            wraplength=530,
        )
        self.feedback.pack(side="left", fill="x", expand=True)
        self.issue_button = ttk.Button(footer, style="Control.TButton")
        self.progress = ttk.Progressbar(
            root, mode="indeterminate", style="Launcher.Horizontal.TProgressbar"
        )
        self.tabs = ttk.Notebook(root, style="Launcher.TNotebook")
        self.tabs.pack(fill="both", expand=True, padx=22, pady=(14, 16))
        self.play_page = tk.Frame(self.tabs, bg=BG)
        self.setup_page = tk.Frame(self.tabs, bg=BG)
        self.tabs.add(self.play_page, text="Play", underline=0)
        self.tabs.add(self.setup_page, text="Setup", underline=0)
        self.tabs.enable_traversal()
        self.build_play()
        self.build_setup()
        self.render()
        if self.start_button.instate(["disabled"]):
            self.tabs.select(self.setup_page)
        root.update_idletasks()
        root.minsize(max(710, root.winfo_reqwidth()), root.winfo_reqheight())
        root.geometry(f"{max(830,root.winfo_reqwidth())}x{max(515,root.winfo_reqheight())}")
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(100, self.poll)
        self.detect()

    def style(self):
        s = ttk.Style(self.root)
        s.theme_use("clam")
        s.configure(
            "Launcher.TNotebook",
            background=BG,
            bordercolor=BG,
            lightcolor=BG,
            darkcolor=BG,
            tabmargins=0,
        )
        s.configure(
            "Launcher.TNotebook.Tab",
            font=(FONT, 11, "bold"),
            padding=(20, 7),
            foreground=MUTED,
            background=BG,
            bordercolor=BG,
            darkcolor=BG,
            borderwidth=0,
        )
        s.map(
            "Launcher.TNotebook.Tab",
            background=[("selected", CARD), ("active", EDGE)],
            foreground=[("selected", GOLD), ("active", FG)],
            padding=[("selected", (20, 7)), ("!selected", (20, 7))],
            lightcolor=[("selected", GOLD), ("!selected", BG)],
        )
        for name, bg, fg, hover in (
            ("Main", GOLD, "#282015", "#ffdb95"),
            ("Control", EDGE, FG, "#3d4c66"),
            ("Link", BAR, ACCENT, EDGE),
        ):
            key = name + ".TButton"
            s.configure(
                key,
                font=(FONT, 10, "bold"),
                padding=(12, 7),
                anchor="center",
                borderwidth=0,
                relief="flat",
                background=bg,
                foreground=fg,
                focuscolor="#7e8eab",
            )
            s.map(
                key,
                background=[("disabled", "#293448"), ("pressed", "#a7adc0"), ("active", hover)],
                foreground=[("disabled", "#8c9ab0"), ("pressed", BG)],
            )
        s.configure(
            "Launcher.TCombobox",
            padding=(9, 7),
            arrowsize=13,
            arrowcolor=FG,
            bordercolor=EDGE,
            lightcolor=EDGE,
            darkcolor=EDGE,
        )
        s.map(
            "Launcher.TCombobox",
            fieldbackground=[("readonly", BAR)],
            foreground=[("readonly", FG)],
            selectbackground=[("readonly", BAR)],
            selectforeground=[("readonly", FG)],
            background=[("readonly", EDGE)],
        )
        self.root.option_add("*TCombobox*Listbox.background", BAR)
        self.root.option_add("*TCombobox*Listbox.foreground", FG)
        s.configure(
            "Launcher.Horizontal.TProgressbar",
            background=GOLD,
            troughcolor=BG,
            borderwidth=0,
            thickness=3,
        )

    def build_play(self):
        play = self.play_page
        play.columnconfigure(0, weight=3)
        play.columnconfigure(1, weight=2)
        play.rowconfigure(0, weight=1)
        controls = tk.Frame(play, bg=CARD, padx=18, pady=14)
        controls.grid(row=0, column=0, sticky="nsew", pady=(9, 0), padx=(0, 8))
        summary = tk.Frame(play, bg=CARD, padx=18, pady=14)
        summary.grid(row=0, column=1, sticky="nsew", pady=(9, 0))
        self.text(controls, "Emulator", 15, FG, True).pack(anchor="w", pady=(0, 7))
        selectors = tk.Frame(controls, bg=CARD)
        selectors.pack(fill="x")
        self.target = tk.StringVar(value=HOST)
        self.combo = ttk.Combobox(
            selectors,
            style="Launcher.TCombobox",
            state="readonly",
            textvariable=self.target,
            width=17,
            font=(FONT, 11),
            values=[HOST],
        )
        self.combo.pack(side="left", fill="x", expand=True)
        self.combo.bind("<<ComboboxSelected>>", self.select_target)
        self.button(selectors, "Refresh MuMu", self.detect).pack(side="right", padx=(6, 0))
        tools = tk.Frame(controls, bg=CARD)
        tools.pack(fill="x", pady=(8, 0))
        self.apk = self.button(tools, "Install APK files", self.apks)
        self.apk.pack(side="left")
        self.recover = self.button(tools, "Restore MuMu", self.restore)
        bar = tk.Frame(controls, bg=CARD)
        bar.pack(side="bottom", fill="x", pady=(15, 0))
        self.start_button = self.button(bar, "Start local session", self.start, style="Main")
        self.open_button = self.button(bar, "Open web panel", self.open_panel, style="Main")
        self.stop_button = self.button(bar, "Stop session", self.stop)
        self.text(summary, "Installation", 15, FG, True).pack(anchor="w", pady=(0, 8))
        for label, var in (("Game content", self.pack_state), ("Local account", self.save_state)):
            self.text(summary, label, 9, MUTED).pack(anchor="w")
            tk.Label(summary, textvariable=var, bg=CARD, fg=FG, font=(FONT, 11, "bold")).pack(
                anchor="w", pady=(0, 6)
            )

    def build_setup(self):
        setup = tk.Frame(self.setup_page, bg=CARD, padx=18, pady=12)
        setup.pack(fill="both", expand=True, pady=(9, 0))
        top = tk.Frame(setup, bg=CARD)
        top.pack(fill="x", pady=(0, 6))
        self.text(top, "Game files", 15, FG, True).pack(side="left")
        self.drive_button = self.button(top, "Choose Drive folder", self.drive, style="Main")
        for title, var in (("Game content", self.pack_state), ("Local account", self.save_state)):
            row = tk.Frame(setup, bg=CARD)
            row.pack(fill="x", pady=3)
            self.text(row, title, 10, FG, True).pack(side="left")
            tk.Label(row, textvariable=var, bg=CARD, fg=MUTED, font=(FONT, 10)).pack(
                side="left", padx=14
            )
            if var is self.pack_state:
                self.content_button = self.button(row, "Select manifest", self.pick_content)
                self.verify_button = self.button(row, "Verify content", self.verify)
                self.retry_button = self.button(
                    row, "Retry installation", self.retry_installation, style="Main"
                )
            else:
                self.save_button = self.button(row, "Select save ZIP", self.pick_save)
                self.save_button.pack(side="right")
        tk.Frame(setup, bg=EDGE, height=1).pack(fill="x", pady=(7, 5))
        tools = tk.Frame(setup, bg=CARD)
        tools.pack(fill="x")
        self.text(tools, "MuMu installation", 10, FG, True).pack(side="left")
        self.button(tools, "Locate MuMu", self.pick_cli).pack(side="right")

    def text(self, parent, value, size, color, bold=False):
        return tk.Label(
            parent,
            text=value,
            bg=parent["bg"],
            fg=color,
            anchor="w",
            font=(FONT, size, "bold" if bold else "normal"),
        )

    def button(self, parent, label, action, style="Control"):
        btn = ttk.Button(parent, text=label, command=action, style=style + ".TButton")
        self.actions.append(btn)
        return btn

    def load_art(self):
        try:
            self.events.put(("art", island_image(self.session.content)))
        except Exception:
            # Optional pack artwork must never block setup or play.
            return

    def selection(self):
        return self.choices.get(self.target.get())

    def remember(self):
        path = self.settings_path.with_suffix(".tmp")
        path.write_text(json.dumps(self.settings), encoding="utf-8")
        path.replace(self.settings_path)

    def select_target(self, event=None):
        self.issue_button.pack_forget()
        self.settings["target"] = self.target.get()
        self.remember()
        self.render()

    def render(self):
        pending = False
        try:
            pending = content_pending(self.session.content)
            content = content_status(self.session.content)
        except (OSError, ValueError, KeyError):
            content = None
            self.pack_state.set("Incomplete installation")
        else:
            self.pack_state.set(
                "Verified · ready to finish" if pending else content or "Waiting for content"
            )
        if content and not self.art_requested:
            self.art_requested = True
            threading.Thread(target=self.load_art, daemon=True).start()
        saved = (self.session.state / "server.sqlite3").is_file()
        self.save_state.set("Working copy ready" if saved else "Waiting for a save")
        running = bool(self.session.workers)
        if self.busy:
            self.sky.set_status("Working…", GOLD)
        elif self.session.panel_port:
            self.sky.set_status("Session active", "#7ce3b9")
        elif content and saved:
            self.sky.set_status("Ready to start", "#7ce3b9")
        else:
            self.sky.set_status("Setup required", GOLD)
        for widget in self.actions:
            widget["state"] = "disabled" if self.busy or running else "normal"
        for button in (self.retry_button, self.content_button, self.verify_button):
            button.pack_forget()
        if pending:
            self.retry_button.pack(side="right")
        elif self.session.content.exists():
            self.verify_button.pack(side="right")
        else:
            self.content_button.pack(side="right")
        if self.session.state.exists():
            self.save_button.pack_forget()
        else:
            self.save_button.pack(side="right")
        if pending or (content and saved):
            self.drive_button.pack_forget()
        else:
            self.drive_button.pack(side="right")
        self.combo["state"] = "disabled" if self.busy or running else "readonly"
        self.start_button["text"] = "Play" if self.selection() else "Start local session"
        self.start_button["state"] = (
            "normal"
            if content and saved and not pending and not running and not self.busy
            else "disabled"
        )
        self.open_button["state"] = (
            "normal" if self.session.panel_port and not self.busy else "disabled"
        )
        self.stop_button["state"] = "normal" if running and not self.busy else "disabled"
        if running:
            self.start_button.pack_forget()
            self.open_button.pack(side="left")
            self.stop_button.pack(side="left", padx=(8, 0))
        else:
            self.open_button.pack_forget()
            self.stop_button.pack_forget()
            self.start_button.pack(side="left")
        self.verify_button["state"] = (
            "normal"
            if self.session.content.exists() and not running and not self.busy
            else "disabled"
        )
        self.apk["state"] = (
            "normal" if self.selection() and not running and not self.busy else "disabled"
        )
        if (
            self.selection()
            and not self.busy
            and not running
            and self.session.bridge_record().get("active")
        ):
            self.recover.pack(side="left", padx=(6, 0))
        else:
            self.recover.pack_forget()

    def report(self, text):
        self.events.put(("status", text))

    def report_progress(self, phase, completed, total):
        self.events.put(("progress", (phase, completed, total)))

    def show_progress(self, phase, completed, total):
        if total:
            self.progress.stop()
            self.progress.configure(mode="determinate", maximum=total, value=completed)
            self.message.set(f"{phase} · {completed:,} / {total:,}")
        else:
            self.progress.configure(mode="indeterminate", maximum=100, value=0)
            self.progress.start(12)
            self.message.set(phase)

    def task(self, status, function, done=None):
        if self.busy:
            return
        self.issue_button.pack_forget()
        self.busy = True
        self.progress.pack(side="bottom", fill="x", before=self.tabs)
        self.show_progress(status, 0, 0)
        self.render()

        def execute():
            try:
                result = function()
                self.events.put(("done", (done, result)))
            except Exception as error:
                self.events.put(("error", error))

        threading.Thread(target=execute, daemon=True).start()

    def poll(self):
        while not self.events.empty():
            kind, value = self.events.get()
            if kind == "art":
                self.sky.set_island(value)
                continue
            if kind == "status":
                self.message.set(value)
                continue
            if kind == "progress":
                self.show_progress(*value)
                continue
            self.busy = False
            self.progress.stop()
            self.progress.pack_forget()
            if kind == "error":
                self.closing = False
                self.render()
                if isinstance(value, SessionIssue):
                    self.show_issue(value)
                else:
                    self.message.set(str(value))
                    messagebox.showerror("Local launcher", str(value), parent=self.root)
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
            except SessionIssue as error:
                self.task(
                    "Closing the remaining services…",
                    self.session.stop,
                    lambda _, issue=error: self.show_issue(issue),
                )
        self.root.after(200, self.poll)

    def show_issue(self, issue):
        actions = {
            "Refresh MuMu": self.detect,
            "Locate MuMu": self.pick_cli,
            "Install APK files": self.apks,
            "Restore MuMu": self.restore,
            "Open Setup": lambda: self.tabs.select(self.setup_page),
            "Open data folder": lambda: os.startfile(self.session.profile),
            "Open log": lambda: subprocess.Popen(["notepad.exe", str(issue.log)]),
            "Retry": self.start,
            "Retry opening game": self.retry_open_game,
        }
        self.message.set(str(issue))
        self.issue_button.configure(text=issue.action, command=actions[issue.action])
        self.issue_button.pack(side="right", padx=(6, 0), before=self.feedback)

    def pick_content(self):
        path = filedialog.askopenfilename(
            title="Select the Drive content manifest",
            filetypes=[("Content manifest", "content-manifest.json")],
        )
        if path:
            self.task(
                "Importing and checking the content pack. This may take several minutes…",
                lambda: install_content(path, self.session.content, progress=self.report_progress),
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
                    install_content(
                        manifest, self.session.content, progress=self.report_progress, save=save
                    )
                elif save:
                    self.report("Checking account integrity…")
                    import_account(save, self.session.state)
                return "Files checked. See installation status above."

            self.task("Preparing the selected files…", prepare)

        self.task("Looking for your Drive files…", discover, choose)

    def retry_installation(self):
        self.task(
            "Finishing installation…",
            lambda: retry_content(self.session.content, progress=self.report_progress),
            lambda _: self.message.set("Content installed. See installation status above."),
        )

    def verify(self):
        self.task(
            "Verifying resource hashes…",
            lambda: check(self.session.content, progress=self.report_progress),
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
            if self.retry_button.winfo_manager():
                self.message.set("Your verified pack is ready. Choose Retry installation in Setup.")
            elif (
                not (self.session.state / "server.sqlite3").is_file()
                or not self.session.content.is_dir()
            ):
                self.message.set("Choose your Drive folder in Setup to prepare this profile.")
            elif preferred != HOST and preferred not in self.choices:
                if self.cli.is_file():
                    self.show_issue(
                        SessionIssue(
                            f"{preferred} was not found. Check the instance in MuMu.",
                            "Refresh MuMu",
                        )
                    )
                else:
                    self.show_issue(
                        SessionIssue("The configured MuMu tool could not be found.", "Locate MuMu")
                    )
            elif self.target.get() == HOST:
                self.message.set("Server only uses separate preview ports.")
            else:
                self.message.set(
                    "Leave the selected instance on its Android home screen, then choose Play."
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
                f"Play Guardian Tales on {target[1]}? The launcher opens the game when the local session is ready. The bridge temporarily changes this instance's routing and certificate trust and restores them on Stop.",
            ):
                return
            self.settings["confirmed"] = list(target)
            self.remember()
        text = (
            f"Guardian Tales opened on {target[1]}."
            if target
            else "Server ready. Open the web panel to explore the preview."
        )
        self.task(
            "Starting…",
            lambda: self.session.start(self.cli, target, self.report, launch_game=bool(target)),
            lambda _: self.message.set(text),
        )

    def retry_open_game(self):
        self.task(
            "Opening Guardian Tales…",
            self.session.open_game,
            lambda _: self.message.set("Guardian Tales opened on the selected instance."),
        )

    def open_panel(self):
        if self.session.panel_port:
            webbrowser.open(f"http://127.0.0.1:{self.session.panel_port}/")

    def check_updates(self):
        if self.busy or self.session.workers:
            return

        def checked(release):
            current = updates.installed_build(self.package)
            if release is None:
                self.message.set("No Windows launcher release has been published yet.")
            elif release.build <= current:
                self.message.set(f"You're up to date (build {current}).")
            elif messagebox.askyesno(
                "Launcher update",
                f"Download build {release.build} ({release.size / (1024 * 1024):.1f} MB) and restart? "
                "Your account, game files and emulator settings will be kept.",
                parent=self.root,
            ):
                self.task(
                    "Downloading launcher update…",
                    lambda: updates.install(self.package, release, self.report),
                    self.restart_after_update,
                )
            else:
                self.message.set(f"Build {release.build} is available.")

        self.task("Checking GitHub for updates…", updates.latest_release, checked)

    def restart_after_update(self, _):
        self.restart = self.closing = True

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
        home = updates.installation_root(portable.parent) / "Player data"
    else:
        home = Path(os.environ["LOCALAPPDATA"]) / "Guardian Tales Launcher Preview"
    root = tk.Tk()
    try:
        home.mkdir(parents=True, exist_ok=True)
        with StateLock(home, filename=".launcher.lock"):
            launcher = Launcher(root, home)
            root.mainloop()
            return 42 if launcher.restart else 0
    except Exception as error:
        messagebox.showerror("Local launcher", str(error), parent=root)
        root.destroy()


if __name__ == "__main__":
    sys.exit(main())
