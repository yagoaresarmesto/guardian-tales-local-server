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
from guardian_tales.runtime.state_lock import StateLock

BG, CARD, EDGE = "#15191f", "#1e252d", "#35404b"
FG, MUTED, ACCENT = "#f0f3f5", "#a9b7c3", "#8bd9c4"
HEADER = "#101419"
HOST = "Server only"
FONT = "Segoe UI"


def dark_title_bar(root):
    if sys.platform == "win32":
        import ctypes

        hwnd = ctypes.c_void_p(int(root.wm_frame(), 0))
        set_attribute = ctypes.windll.dwmapi.DwmSetWindowAttribute
        # Older Windows versions ignore unsupported frame attributes.
        use_dark = ctypes.c_int(1)
        caption = ctypes.c_uint32(int.from_bytes(bytes.fromhex(HEADER[1:]), "little"))
        set_attribute(hwnd, 20, ctypes.byref(use_dark), ctypes.sizeof(use_dark))
        set_attribute(hwnd, 35, ctypes.byref(caption), ctypes.sizeof(caption))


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
        self.profile_ready = None
        self.pack_state = tk.StringVar()
        self.save_state = tk.StringVar()
        self.message = tk.StringVar(value="Choose your Drive folder to set up this profile.")
        root.title("Guardian Tales · Local launcher")
        if sys.platform == "win32":
            root.iconbitmap(default=str(Path(__file__).with_name("launcher.ico")))
        root.configure(bg=BG)
        self.style()
        masthead = tk.Frame(root, bg=HEADER, padx=26, pady=13)
        masthead.pack(fill="x")
        self.text(masthead, "Guardian Tales", 17, FG, True).pack(side="left")
        tk.Frame(masthead, bg=EDGE, width=1, height=20).pack(side="left", padx=14)
        packaged = (self.package / updates.STAMP).is_file() and (
            self.package / "Launcher.exe"
        ).is_file()
        edition = "Local launcher"
        if packaged:
            try:
                edition += f"  ·  Build {updates.installed_build(self.package)}"
            except (OSError, ValueError):
                pass
        self.text(masthead, edition, 10, MUTED).pack(side="left")
        self.status_label = tk.Label(masthead, font=(FONT, 10, "bold"), padx=10, pady=3, bd=0)
        self.status_label.pack(side="right")

        footer = tk.Frame(root, bg=CARD, padx=24, pady=9)
        footer.pack(side="bottom", fill="x")
        tk.Frame(root, height=1, bg=EDGE).pack(side="bottom", fill="x")
        folder = self.button(
            footer, "Open data folder", lambda: os.startfile(profile), style="Link"
        )
        folder.pack(side="right", padx=(12, 0))
        if packaged:
            self.button(footer, "Check for updates", self.check_updates, style="Link").pack(
                side="right"
            )
        self.feedback = tk.Label(
            footer,
            textvariable=self.message,
            bg=CARD,
            fg=MUTED,
            font=(FONT, 10),
            justify="left",
            anchor="w",
            width=1,
        )
        self.feedback.pack(side="left", fill="x", expand=True)
        self.feedback.bind(
            "<Configure>", lambda e: self.feedback.configure(wraplength=max(1, e.width - 6))
        )
        self.issue_button = ttk.Button(footer, style="Control.TButton")
        self.progress = ttk.Progressbar(
            root, mode="indeterminate", style="Launcher.Horizontal.TProgressbar"
        )
        self.tabs = ttk.Notebook(root, style="Launcher.TNotebook")
        self.tabs.pack(fill="both", expand=True, padx=26, pady=(14, 16))
        self.play_page = tk.Frame(self.tabs, bg=BG)
        self.setup_page = tk.Frame(self.tabs, bg=BG)
        self.tabs.add(self.play_page, text="Play", underline=0)
        self.tabs.add(self.setup_page, text="Setup", underline=0)
        self.tabs.enable_traversal()
        self.build_play()
        self.build_setup()
        self.render()
        root.update_idletasks()
        dark_title_bar(root)
        root.minsize(max(680, root.winfo_reqwidth()), root.winfo_reqheight())
        root.geometry(f"{max(850,root.winfo_reqwidth())}x{max(485,root.winfo_reqheight())}")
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
            borderwidth=0,
        )
        s.configure(
            "Launcher.TNotebook.Tab",
            font=(FONT, 11, "bold"),
            padding=(17, 5),
            foreground=MUTED,
            background=BG,
            bordercolor=BG,
            darkcolor=BG,
            borderwidth=0,
        )
        s.map(
            "Launcher.TNotebook.Tab",
            background=[("selected", "#263d3b"), ("active", CARD)],
            foreground=[("selected", ACCENT), ("active", FG)],
            lightcolor=[("selected", "#263d3b"), ("!selected", BG)],
            padding=[("selected", (16, 5)), ("!selected", (16, 5))],
        )
        for name, bg, fg, hover in (
            ("Main", ACCENT, "#0d2823", "#aaead9"),
            ("Control", "#303b45", FG, "#404d58"),
            ("Link", CARD, ACCENT, "#2a383d"),
        ):
            key = name + ".TButton"
            s.configure(
                key,
                font=(FONT, 10, "bold"),
                padding=(14, 8) if name == "Main" else (10, 6),
                anchor="center",
                borderwidth=0,
                relief="flat",
                background=bg,
                foreground=fg,
                focuscolor="#7e8eab",
            )
            s.map(
                key,
                background=[("disabled", "#29313a"), ("pressed", hover), ("active", hover)],
                foreground=[("disabled", "#95a3af"), ("pressed", fg)],
            )
        s.configure(
            "Launcher.TCombobox",
            padding=(9, 7),
            arrowsize=13,
            arrowcolor=FG,
            fieldbackground=BG,
            background=EDGE,
            bordercolor=EDGE,
            lightcolor=EDGE,
            darkcolor=EDGE,
        )
        s.map(
            "Launcher.TCombobox",
            fieldbackground=[("disabled", CARD), ("readonly", BG)],
            foreground=[("disabled", MUTED), ("readonly", FG)],
            selectbackground=[("readonly", BG)],
            selectforeground=[("readonly", FG)],
            background=[("readonly", "#303b45")],
        )
        self.root.option_add("*TCombobox*Listbox.background", CARD)
        self.root.option_add("*TCombobox*Listbox.foreground", FG)
        self.root.option_add("*TCombobox*Listbox.selectBackground", "#36564e")
        self.root.option_add("*TCombobox*Listbox.selectForeground", FG)
        s.configure(
            "Launcher.Horizontal.TProgressbar",
            background=ACCENT,
            troughcolor=EDGE,
            bordercolor=EDGE,
            lightcolor=ACCENT,
            darkcolor=ACCENT,
            borderwidth=0,
            thickness=3,
        )

    def build_play(self):
        play = self.play_page
        play.columnconfigure(0, weight=3)
        play.columnconfigure(1, weight=2)
        self.text(play, "Local session", 23, FG, True).grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(16, 0)
        )
        self.play_hint = self.text(play, "", 10, MUTED)
        self.play_hint.grid(row=1, column=0, columnspan=2, sticky="w", pady=(1, 16))
        controls = self.card(play)
        controls.grid(row=2, column=0, sticky="nsew", padx=(0, 12))
        summary = self.card(play)
        summary.grid(row=2, column=1, sticky="nsew")
        self.text(controls, "Session destination", 12, FG, True).pack(anchor="w", pady=(0, 12))
        selectors = tk.Frame(controls, bg=CARD)
        selectors.pack(fill="x")
        self.target = tk.StringVar(value=HOST)
        self.combo = ttk.Combobox(
            selectors,
            style="Launcher.TCombobox",
            state="readonly",
            textvariable=self.target,
            width=15,
            font=(FONT, 11),
            values=[HOST],
        )
        self.combo.pack(side="left", fill="x", expand=True)
        self.combo.bind("<<ComboboxSelected>>", self.select_target)
        self.button(selectors, "Refresh MuMu", self.detect).pack(side="right", padx=(6, 0))
        self.rule(controls, (16, 12))
        bar = tk.Frame(controls, bg=CARD)
        bar.pack(fill="x")
        self.start_button = self.button(bar, "Start local session", self.start, style="Main")
        self.open_button = self.button(bar, "Open web panel", self.open_panel, style="Main")
        self.stop_button = self.button(bar, "Stop session", self.stop)
        tools = tk.Frame(controls, bg=CARD)
        tools.pack(fill="x", pady=(6, 0))
        self.apk = self.button(tools, "Install APK files", self.apks, style="Link")
        self.recover = self.button(tools, "Restore MuMu", self.restore, style="Link")
        self.text(summary, "Installation", 12, FG, True).pack(anchor="w", pady=(0, 12))
        for label, var in (("Game content", self.pack_state), ("Local account", self.save_state)):
            self.text(summary, label, 10, MUTED).pack(anchor="w")
            tk.Label(summary, textvariable=var, bg=CARD, fg=FG, font=(FONT, 11), bd=0).pack(
                anchor="w", pady=(1, 9)
            )

    def build_setup(self):
        top = tk.Frame(self.setup_page, bg=BG)
        top.pack(fill="x", pady=(16, 15))
        intro = tk.Frame(top, bg=BG)
        intro.pack(side="left", fill="x", expand=True)
        self.setup_heading = self.text(intro, "Set up your launcher", 23, FG, True)
        self.setup_heading.pack(anchor="w")
        self.setup_hint = self.text(
            intro, "Choose the Drive folder with your content pack and account ZIP.", 10, MUTED
        )
        self.setup_hint.pack(anchor="w", pady=(1, 0))
        self.drive_button = self.button(top, "Choose Drive folder", self.drive, style="Main")
        setup = self.card(self.setup_page)
        setup.pack(fill="x")
        for title, var in (
            ("Game content", self.pack_state),
            ("Local account", self.save_state),
            ("MuMu Player", None),
        ):
            row = tk.Frame(setup, bg=CARD)
            row.pack(fill="x")
            detail = tk.Frame(row, bg=CARD)
            detail.pack(side="left")
            self.text(detail, title, 11, FG, True).pack(anchor="w")
            if var is not None:
                tk.Label(detail, textvariable=var, bg=CARD, fg=MUTED, font=(FONT, 10), bd=0).pack(
                    anchor="w"
                )
            else:
                self.emulator_state = self.text(detail, "", 10, MUTED)
                self.emulator_state.pack(anchor="w")
            if var is self.pack_state:
                self.content_button = self.button(row, "Select manifest", self.pick_content)
                self.verify_button = self.button(row, "Verify content", self.verify)
                self.retry_button = self.button(
                    row, "Retry installation", self.retry_installation, style="Main"
                )
            elif var is self.save_state:
                self.save_button = self.button(row, "Select save ZIP", self.pick_save)
                self.save_button.pack(side="right")
            else:
                self.button(row, "Locate MuMu", self.pick_cli).pack(side="right")
            if var is not None:
                self.rule(setup, (9, 9))

    def card(self, parent):
        return tk.Frame(
            parent, bg=CARD, highlightbackground=EDGE, highlightthickness=1, padx=18, pady=15
        )

    def rule(self, parent, pady):
        tk.Frame(parent, bg=EDGE, height=1).pack(fill="x", pady=pady)

    def text(self, parent, value, size, color, bold=False):
        return tk.Label(
            parent,
            text=value,
            bg=parent["bg"],
            fg=color,
            anchor="w",
            bd=0,
            font=(FONT, size, "bold" if bold else "normal"),
        )

    def button(self, parent, label, action, style="Control"):
        btn = ttk.Button(parent, text=label, command=action, style=style + ".TButton")
        self.actions.append(btn)
        return btn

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
        if self.profile_ready:
            self.message.set(
                "Leave the selected instance on its Android home screen."
                if self.selection()
                else "Server only uses separate preview ports."
            )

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
        saved = (self.session.state / "server.sqlite3").is_file()
        self.save_state.set("Working copy ready" if saved else "Waiting for a save")
        running = bool(self.session.workers)
        ready = bool(content and saved and not pending)
        restore_needed = (
            self.selection()
            and not running
            and not self.busy
            and self.session.bridge_record().get("active")
        )
        if self.profile_ready is None or ready != self.profile_ready:
            self.tabs.select(self.play_page if ready else self.setup_page)
            self.profile_ready = ready
        self.setup_heading.configure(
            text="Installation settings" if ready else "Set up your launcher"
        )
        self.setup_hint.configure(
            text=(
                "Manage your local files and emulator."
                if ready
                else "Choose the Drive folder with your content pack and account ZIP."
            )
        )
        self.emulator_state.configure(
            text=(
                "Emulator tool detected"
                if self.cli.is_file()
                else "Locate the emulator to play on Android"
            )
        )
        if not ready:
            hint = "Finish importing your files in Setup to start a session."
        elif self.session.panel_port:
            hint = "Your local session is running."
        elif restore_needed:
            hint = "Restore the previous MuMu session before starting a new one."
        elif self.selection():
            hint = "Start Guardian Tales on the selected MuMu instance."
        else:
            hint = "Start the backend and open the web panel, or select a MuMu instance to play."
        self.play_hint.configure(text=hint)
        if self.busy:
            state, color, surface = "Working…", "#fff1cd", "#544629"
        elif self.session.panel_port:
            state, color, surface = "Session active", "#cbf5e6", "#275449"
        elif restore_needed:
            state, color, surface = "Recovery needed", "#f7e6be", "#524735"
        elif ready:
            state, color, surface = "Ready to start", "#cbf5e6", "#275449"
        else:
            state, color, surface = "Setup required", "#f7e6be", "#524735"
        self.status_label.configure(text=state, fg=color, bg=surface)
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
        if self.selection() and not running:
            self.apk.pack(side="left")
        else:
            self.apk.pack_forget()
        if restore_needed:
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
                self.message.set("Keep content-manifest.json beside its ZIP parts.")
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
