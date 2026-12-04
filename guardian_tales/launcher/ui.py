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
from guardian_tales.launcher.appearance import (
    BG,
    CARD,
    EDGE,
    FEATURE,
    FG,
    FONT,
    HEADER,
    LILAC,
    MINT,
    MUTED,
    Appearance,
)
from guardian_tales.launcher.session import (
    Session,
    SessionIssue,
    find_mumu_cli,
    install_apks,
    instances,
)
from guardian_tales.launcher.setup import (
    ACCOUNT_CHECK,
    content_pending,
    content_status,
    import_account,
    install_content,
    retry_content,
)
from guardian_tales.runtime.state_lock import StateLock

HOST = "Server only"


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


class InlineStatus(tk.Frame):
    """Show an operation and its recovery action beside the control that started it."""

    def __init__(self, parent, *, replaces=None):
        super().__init__(parent, bg=parent["bg"])
        self.replaces = replaces
        self.columnconfigure(0, weight=1)
        self.label = tk.Label(
            self, bg=self["bg"], fg=MUTED, font=(FONT, 10), anchor="w", justify="left", width=1
        )
        self.label.grid(row=0, column=0, sticky="ew")
        self.label.bind("<Configure>", lambda e: self.label.configure(wraplength=max(1, e.width)))
        self.action = ttk.Button(self, style="Control.TButton")
        self.track = tk.Frame(self, height=9, bg=EDGE)
        self.bar = ttk.Progressbar(self.track, style="Launcher.Horizontal.TProgressbar")
        self.bar.place(relwidth=1, relheight=1)

    def set(self, text, *, warning=False):
        if self.replaces is not None:
            self.replaces.pack_forget()
        self.master.pack_propagate(True)
        self.label.configure(text=text, fg="#ffcc91" if warning else MUTED)
        self.pack(fill="x", pady=(5, 0))

    def progress(self, phase, completed, total):
        self.track.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(4, 1))
        if total:
            self.bar.stop()
            self.bar.configure(mode="determinate", maximum=total, value=completed)
            self.set(f"{phase} · {completed:,} / {total:,}")
        else:
            self.bar.configure(mode="indeterminate")
            self.bar.start(14)
            self.set(phase)

    def clear(self):
        self.bar.stop()
        self.track.grid_remove()
        self.action.grid_remove()
        self.pack_forget()
        self.master.pack_propagate(False)
        self.master.configure(height=1)
        if self.replaces is not None:
            self.replaces.pack(anchor="w")

    def offer(self, label, command):
        self.action.configure(text=label, command=command)
        self.action.grid(row=0, column=1, padx=(10, 0), sticky="e")


class Launcher:
    def __init__(self, root, profile):
        self.root = root
        self.session = Session(profile)
        self.settings_path = profile / "launcher.json"
        self.settings = (
            json.loads(self.settings_path.read_text()) if self.settings_path.exists() else {}
        )
        self.cli = find_mumu_cli(self.settings.get("cli"))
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
        self.offline = set()
        root.title("Guardian Tales · Local launcher")
        if sys.platform == "win32":
            root.iconbitmap(default=str(Path(__file__).with_name("launcher.ico")))
        root.configure(bg=BG)
        self.appearance = Appearance(root)
        masthead = tk.Frame(root, bg=HEADER, padx=26, pady=9)
        masthead.pack(fill="x")
        masthead.columnconfigure((0, 2), weight=1, uniform="side")
        brand = tk.Frame(masthead, bg=HEADER)
        brand.grid(row=0, column=0, sticky="w")
        tk.Label(brand, image=self.appearance.icons["brand", "light"], bg=HEADER, bd=0).grid(
            row=0, column=0, rowspan=2, padx=(0, 10)
        )
        self.text(brand, "Guardian Tales", 17, FG, True).grid(row=0, column=1, sticky="sw")
        self.text(brand, "Local launcher", 9, MUTED).grid(row=1, column=1, sticky="nw")
        packaged = (self.package / updates.STAMP).is_file() and (
            self.package / "Launcher.exe"
        ).is_file()
        self.status_label = ttk.Label(masthead, background=HEADER)
        self.status_label.grid(row=0, column=2, sticky="e")
        nav = tk.Frame(masthead, bg=HEADER)
        nav.grid(row=0, column=1)

        footer = tk.Frame(root, bg=HEADER, padx=24, pady=7)
        footer.pack(side="bottom", fill="x")
        tk.Frame(root, height=1, bg=EDGE).pack(side="bottom", fill="x")
        version = "Development build"
        if packaged:
            try:
                version = updates.installed_label(self.package)
            except (OSError, ValueError):
                version = "Windows launcher"
        self.text(footer, version, 10, MUTED).pack(side="left")
        folder = self.button(
            footer, "Open data folder", lambda: os.startfile(profile), style="Link", icon="open"
        )
        folder.pack(side="right", padx=(12, 0))
        if packaged:
            self.button(
                footer, "Check for updates", self.check_updates, style="Link", icon="update"
            ).pack(side="right")
        update_area = tk.Frame(root, bg=BG, padx=26)
        update_area.pack(side="bottom", fill="x")
        self.update_status = InlineStatus(update_area)
        self.tabs = ttk.Notebook(root, style="Launcher.TNotebook", takefocus=False)
        self.tabs.pack(fill="both", expand=True, padx=26, pady=(14, 16))
        self.play_page = tk.Frame(self.tabs, bg=BG)
        self.setup_page = tk.Frame(self.tabs, bg=BG)
        self.navigation = tk.StringVar()
        for title, page, icon in (
            ("Play", self.play_page, "play"),
            ("Setup", self.setup_page, "setup"),
        ):
            self.tabs.add(page, text=title, underline=0)
            ttk.Radiobutton(
                nav,
                text=title,
                image=self.appearance.icons[icon, "light"],
                compound="left",
                variable=self.navigation,
                value=str(page),
                style="Nav.TRadiobutton",
                command=lambda selected=page: self.tabs.select(selected),
            ).pack(side="left", padx=2)
        self.tabs.bind("<<NotebookTabChanged>>", lambda _: self.navigation.set(self.tabs.select()))
        self.tabs.enable_traversal()
        self.build_play()
        self.build_setup()
        self.feedback = self.play_status
        self.render()
        root.update_idletasks()
        dark_title_bar(root)
        # Reserve room for wrapped feedback and a recovery action at the current display scale.
        notice_height = self.play_status.label.winfo_reqheight() * 2
        height = max(485, root.winfo_reqheight() + notice_height)
        root.minsize(max(680, root.winfo_reqwidth()), height)
        root.geometry(f"{max(850, root.winfo_reqwidth())}x{height}")
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(100, self.poll)
        self.detect()

    def build_play(self):
        session_area = tk.Frame(self.play_page, bg=BG)
        session_area.pack(expand=True, fill="x", pady=(5, 10))
        card = self.card(session_area, feature=True)
        top = tk.Frame(card, bg=FEATURE)
        top.pack(fill="x")
        bar = tk.Frame(top, bg=FEATURE)
        bar.pack(side="right", padx=(10, 0))
        self.start_button = self.button(
            bar, "Start local session", self.start, style="Main", icon="play"
        )
        self.open_button = self.button(
            bar, "Open web panel", self.open_panel, style="Main", icon="panel"
        )
        self.stop_button = self.button(bar, "Stop session", self.stop, icon="stop")
        for primary in (self.start_button, self.open_button):
            primary.configure(width=15)
        self.destination_icon = self.icon_tile(top, "device", "Busy")
        self.destination_icon.pack(side="left", padx=(0, 14))
        destination = tk.Frame(top, bg=FEATURE)
        destination.pack(side="left", fill="x", expand=True)
        self.text(destination, "Session destination", 10, LILAC, True).pack(anchor="w")
        self.target = tk.StringVar(value=HOST)
        self.selector = ttk.Menubutton(destination, style="Target.TMenubutton", text=HOST)
        self.selector.pack(anchor="w")
        self.target_menu = tk.Menu(
            self.selector,
            tearoff=False,
            font=(FONT, 11),
            bg=CARD,
            fg=FG,
            selectcolor=MINT,
            activebackground="#403952",
            activeforeground=FG,
        )
        self.selector.configure(menu=self.target_menu)
        self.platform = self.text(destination, "", 10, MUTED)
        self.platform.pack(anchor="w", pady=(1, 0))
        card_area = tk.Frame(card, bg=FEATURE)
        card_area.pack(fill="x")
        self.play_status = InlineStatus(card_area)
        self.rule(card, (19, 12))
        readiness = tk.Frame(card, bg=FEATURE)
        readiness.pack(fill="x")
        self.files_ready = self.text(readiness, "", 10, MINT)
        self.files_ready.pack(side="left")
        tk.Frame(readiness, bg="#504b66", width=1, height=14).pack(side="left", padx=14)
        self.account_ready = self.text(readiness, "", 10, MINT)
        self.account_ready.pack(side="left")
        tools = tk.Frame(session_area, bg=BG)
        tools.pack(fill="x", pady=(12, 0))
        self.button(tools, "Refresh MuMu", self.detect, icon="refresh").pack(side="left")
        self.apk = self.button(tools, "Install APK files", self.apks, icon="install")
        self.recover = self.button(tools, "Restore MuMu", self.restore, icon="restore")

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
        self.drive_button = self.button(
            top, "Choose Drive folder", self.drive, style="Main", icon="folder"
        )
        for title, var, icon in (
            ("Game files", self.pack_state, "files"),
            ("Local account", self.save_state, "account"),
            ("MuMu Player", None, "device"),
        ):
            setup = self.card(self.setup_page, pady=(0, 7))
            row = tk.Frame(setup, bg=CARD)
            row.pack(fill="x")
            badge = self.icon_tile(row, icon, "Busy")
            badge.pack(side="left", padx=(0, 12))
            detail = tk.Frame(row, bg=CARD)
            detail.pack(side="left")
            self.text(detail, title, 11, FG, True).pack(anchor="w")
            if var is not None:
                state_label = tk.Label(
                    detail, textvariable=var, bg=CARD, fg=MUTED, font=(FONT, 10), bd=0
                )
                state_label.pack(anchor="w")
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
            area = tk.Frame(setup, bg=CARD)
            area.pack(fill="x")
            if var is self.pack_state:
                self.files_status = InlineStatus(area, replaces=state_label)
                self.files_icon = badge
            elif var is self.save_state:
                self.account_status = InlineStatus(area, replaces=state_label)
                self.account_icon = badge
            else:
                self.mumu_status = InlineStatus(area, replaces=self.emulator_state)
                self.mumu_icon = badge

    def icon_tile(self, parent, icon, tone):
        return ttk.Label(
            parent,
            image=self.appearance.icons[icon, "light"],
            background=parent["bg"],
            style=f"{tone}.Status.TLabel",
            padding=(9, 8),
            anchor="center",
        )

    def card(self, parent, *, feature=False, pady=0):
        surface = ttk.Frame(
            parent,
            style="Feature.TFrame" if feature else "Card.TFrame",
            padding=(22, 18) if feature else (15, 8),
        )
        surface.pack(fill="x", pady=pady)
        inner = tk.Frame(surface, bg=FEATURE if feature else CARD)
        inner.pack(fill="both", expand=True)
        return inner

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

    def button(self, parent, label, action, style="Control", *, icon=None):
        surface = {CARD: "Card.", FEATURE: "Feature."}.get(parent["bg"], "")
        btn = ttk.Button(parent, text=label, command=action, style=surface + style + ".TButton")
        if icon:
            icons = self.appearance.icons
            btn.configure(
                image=(
                    icons[icon, "dark" if style == "Main" else "light"],
                    "disabled",
                    icons[icon, "light"],
                ),
                compound="left",
            )
        self.actions.append(btn)
        return btn

    def selection(self):
        return self.choices.get(self.target.get())

    def remember(self):
        path = self.settings_path.with_suffix(".tmp")
        path.write_text(json.dumps(self.settings), encoding="utf-8")
        path.replace(self.settings_path)

    def select_target(self, event=None):
        self.play_status.clear()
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
        target = self.selection()
        self.selector.configure(text=target[1] if target else HOST)
        self.destination_icon.configure(
            image=self.appearance.icons["device" if target else "server", "light"]
        )
        if target:
            platform = f"MuMu Player 12 · Instance {target[0]}"
            if self.target.get() in self.offline and not running:
                platform += "  ·  Offline — start this instance in MuMu, then refresh"
        else:
            platform = "Local backend and web panel"
        self.platform.configure(text=platform)
        files = "✓ Game files verified" if content and not pending else "Game files pending"
        account = "✓ Account ready" if saved else "Account pending"
        self.files_ready.configure(text=files, fg=MINT if content and not pending else MUTED)
        self.account_ready.configure(text=account, fg=MINT if saved else MUTED)
        for badge, complete in (
            (self.files_icon, bool(content and not pending)),
            (self.account_icon, saved),
            (self.mumu_icon, self.cli.is_file()),
        ):
            badge.configure(style="Ready.Status.TLabel" if complete else "Busy.Status.TLabel")
        if self.busy:
            state, tone = "Working…", "Busy"
        elif self.session.panel_port:
            state, tone = "Session active", "Ready"
        elif restore_needed:
            state, tone = "Recovery needed", "Attention"
        elif ready and self.target.get() in self.offline:
            state, tone = "Instance offline", "Attention"
        elif ready:
            state, tone = "Ready to start", "Ready"
        else:
            state, tone = "Setup required", "Attention"
        self.status_label.configure(text=f"●  {state}", style=f"{tone}.Status.TLabel")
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
        self.selector["state"] = "disabled" if self.busy or running else "normal"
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
            self.open_button.pack(side="right")
            self.stop_button.pack(side="right", padx=(0, 8))
        else:
            self.open_button.pack_forget()
            self.stop_button.pack_forget()
            self.start_button.pack(side="right")
        self.verify_button["state"] = (
            "normal"
            if self.session.content.exists() and not running and not self.busy
            else "disabled"
        )
        self.apk["state"] = (
            "normal" if self.selection() and not running and not self.busy else "disabled"
        )
        if self.selection() and not running:
            self.apk.pack(side="left", padx=(6, 0))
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
        if phase == ACCOUNT_CHECK and self.feedback is self.files_status:
            self.files_status.clear()
            self.feedback = self.account_status
            self.feedback.clear()
        self.feedback.progress(phase, completed, total)

    def task(self, status, function, done=None, *, notice=None):
        if self.busy:
            return
        self.feedback.clear()
        self.feedback = notice or self.play_status
        self.busy = True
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
                self.feedback.set(value)
                continue
            if kind == "progress":
                self.show_progress(*value)
                continue
            self.busy = False
            self.feedback.clear()
            if kind == "error":
                self.closing = False
                self.render()
                if self.feedback is self.play_status:
                    self.tabs.select(self.play_page)
                elif self.feedback is not self.update_status:
                    self.tabs.select(self.setup_page)
                if isinstance(value, SessionIssue):
                    self.show_issue(value)
                else:
                    detail = str(value) or "Operation failed."
                    self.feedback.set(detail.splitlines()[0][:150], warning=True)
                    self.feedback.offer(
                        "Details",
                        lambda message=detail: messagebox.showerror(
                            "Local launcher", message, parent=self.root
                        ),
                    )
            else:
                callback, result = value
                if callback:
                    callback(result)
                elif result:
                    self.feedback.set(result)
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
        self.feedback.set(str(issue), warning=True)
        self.feedback.offer(issue.action, actions[issue.action])

    def pick_content(self):
        path = filedialog.askopenfilename(
            title="Select the Drive content manifest",
            filetypes=[("Content manifest", "content-manifest.json")],
        )
        if path:
            self.task(
                "Importing and checking the content pack. This may take several minutes…",
                lambda: install_content(path, self.session.content, progress=self.report_progress),
                lambda _: self.files_status.set("Content verified."),
                notice=self.files_status,
            )

    def pick_save(self):
        path = filedialog.askopenfilename(
            title="Select the account backup", filetypes=[("Save archive", "*.zip")]
        )
        if path:
            self.task(
                "Verifying and importing the account…",
                lambda: import_account(path, self.session.state),
                lambda _: self.account_status.set("Account imported."),
                notice=self.account_status,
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
                    import_account(save, self.session.state)

            if manifest or save:
                self.task(
                    "Preparing the selected files…" if manifest else "Checking account integrity…",
                    prepare,
                    notice=self.files_status if manifest else self.account_status,
                )

        self.task(
            "Looking for your Drive files…",
            discover,
            choose,
            notice=(self.account_status if self.session.content.exists() else self.files_status),
        )

    def retry_installation(self):
        self.task(
            "Finishing installation…",
            lambda: retry_content(self.session.content, progress=self.report_progress),
            notice=self.files_status,
        )

    def verify(self):
        self.task(
            "Verifying resource hashes…",
            lambda: check(self.session.content, progress=self.report_progress),
            lambda result: self.files_status.set(
                f"Verified {result['resource_files']:,} resources and {result['reference_files']} references."
            ),
            notice=self.files_status,
        )

    def detect(self, notice=None):
        self.cli = find_mumu_cli(self.settings.get("cli"))
        if notice is None:
            notice = (
                self.mumu_status if self.tabs.select() == str(self.setup_page) else self.play_status
            )

        def found(rows):
            self.choices = {HOST: None}
            self.offline.clear()
            self.target_menu.delete(0, "end")
            self.target_menu.add_radiobutton(
                label=HOST, value=HOST, variable=self.target, command=self.select_target
            )
            for index, name, started in rows:
                # Keep the selection key used by existing launcher profiles.
                key = f"MuMu {index} · {name}"
                self.choices[key] = (index, name)
                if started is False:
                    self.offline.add(key)
                self.target_menu.add_radiobutton(
                    label=f"{name}  ·  Instance {index}",
                    value=key,
                    variable=self.target,
                    command=self.select_target,
                )
            preferred = self.settings.get("target", HOST)
            self.target.set(preferred if preferred in self.choices else HOST)
            if preferred not in self.choices and self.profile_ready:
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

        self.task(
            "Finding dedicated MuMu instances…", lambda: instances(self.cli), found, notice=notice
        )

    def pick_cli(self):
        path = filedialog.askopenfilename(
            title="Locate MuMu's instance tool", filetypes=[("MuMu CLI", "mumu-cli.exe")]
        )
        if path:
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
                lambda _: self.feedback.set("Instance restored."),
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

        def started(_):
            self.offline.discard(self.target.get())
            self.play_status.set(text)

        self.task(
            "Starting…",
            lambda: self.session.start(self.cli, target, self.report, launch_game=bool(target)),
            started,
        )

    def retry_open_game(self):
        self.task(
            "Opening Guardian Tales…",
            self.session.open_game,
            lambda _: self.feedback.set("Guardian Tales opened on the selected instance."),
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
                self.feedback.set("No Windows launcher release has been published yet.")
            elif release.build <= current:
                self.feedback.set(f"You're up to date ({updates.installed_label(self.package)}).")
            elif messagebox.askyesno(
                "Launcher update",
                f"Download {release.label.lower()} ({release.size / (1024 * 1024):.1f} MB) and restart? "
                "Your account, game files and emulator settings will be kept.",
                parent=self.root,
            ):
                self.task(
                    "Downloading launcher update…",
                    lambda: updates.install(self.package, release, self.report),
                    self.restart_after_update,
                    notice=self.update_status,
                )
            else:
                self.feedback.set(f"{release.label} is available.")

        self.task(
            "Checking GitHub for updates…",
            updates.latest_release,
            checked,
            notice=self.update_status,
        )

    def restart_after_update(self, _):
        self.restart = self.closing = True

    def stop(self):
        self.task(
            "Stopping local services…",
            self.session.stop,
            lambda _: self.feedback.set("Session stopped."),
        )

    def close(self):
        if self.busy:
            self.feedback.set("Please wait for the current operation to finish before closing.")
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
