# SPDX-License-Identifier: Apache-2.0
"""Dark launcher surfaces and controls, drawn by Tk at the current display scale."""

import math
import tkinter as tk
from pathlib import Path
from tkinter import ttk

BG, HEADER, CARD, FEATURE = "#10121b", "#161824", "#1c2030", "#24243b"
EDGE, FG, MUTED = "#35394d", "#f6f4ff", "#b4b6cd"
MINT, LILAC, GOLD = "#a3f2d1", "#c5b7ff", "#ffcb91"
FONT = "Segoe UI"


class Appearance:
    def __init__(self, root):
        self.root = root
        self.style = s = ttk.Style(root)
        s.theme_use("clam")
        s.configure(".", background=BG, foreground=FG, bordercolor=BG, lightcolor=BG, darkcolor=BG)
        self.scale = root.winfo_fpixels("1i") / 96
        self.images = {}
        self.icons = {}
        sheet = tk.PhotoImage(master=root, file=Path(__file__).with_name("controls.png"))
        names = "brand play panel folder refresh install stop files account device setup server update open restore"
        # The atlas includes prefiltered sizes so Windows scaling never pixelates thin strokes.
        sizes = (16, 24, 32, 48)
        for column, name in enumerate(names.split()):
            target = (44 if name == "brand" else 18) * self.scale
            size = min(sizes, key=lambda value: abs(value - target))
            top = 2 * sum(s for s in sizes if s < size)
            for row, variant in enumerate(("light", "dark")):
                if name == "brand" and row:
                    continue
                image = tk.PhotoImage(master=root)
                root.tk.call(
                    image,
                    "copy",
                    sheet,
                    "-from",
                    size * column,
                    top + size * row,
                    size * (column + 1),
                    top + size * (row + 1),
                )
                self.icons[name, variant] = image

        for name, normal, hover, pressed, border, ink in (
            ("Main", MINT, "#c2ffe5", "#76d7ac", MINT, "#102e24"),
            ("Control", "#2a2e42", "#383d56", "#24283b", "#41465d", FG),
            ("Link", HEADER, "#272a3b", "#1d202f", HEADER, MUTED),
        ):
            element = self.surface(
                name,
                8,
                (normal, border),
                [
                    ("disabled", ("#252839", "#303446")),
                    ("pressed", (pressed, pressed)),
                    ("focus", (hover, LILAC if name != "Main" else "#ffffff")),
                    ("active", (hover, hover)),
                ],
            )
            key = name + ".TButton"
            self.label_layout(key, element, "Button")
            s.configure(
                key,
                background=HEADER if name == "Link" else BG,
                foreground=ink,
                font=(FONT, 11 if name == "Main" else 10, "bold"),
                anchor="center",
                padding=(17, 10) if name == "Main" else (11, 6),
            )
            s.map(key, foreground=[("disabled", "#9395aa")])
            for prefix, backdrop in (
                ("", HEADER if name == "Link" else BG),
                ("Card.", CARD),
                ("Feature.", FEATURE),
            ):
                s.configure(prefix + key, background=backdrop)
                s.map(prefix + key, background=[("disabled", backdrop), ("!disabled", backdrop)])

        for name, fill, border in (("Card", CARD, EDGE), ("Feature", FEATURE, "#44415f")):
            element = self.surface(name, 13, (fill, border))
            s.layout(name + ".TFrame", [(element, {"sticky": "nswe"})])
        for name, fill, ink in (
            ("Ready", "#19362f", MINT),
            ("Attention", "#3b3028", GOLD),
            ("Busy", "#342c4b", LILAC),
        ):
            element = self.surface(name, 11, (fill, fill))
            key = name + ".Status.TLabel"
            self.label_layout(key, element, "Label")
            s.configure(key, foreground=ink, font=(FONT, 10, "bold"), padding=(6, 1))

        s.configure("Launcher.TNotebook", background=BG, borderwidth=0, tabmargins=0)
        s.layout("Launcher.TNotebook.Tab", [])
        tab = self.surface(
            "Nav",
            8,
            (HEADER, HEADER),
            [
                ("selected", "focus", ("#38324f", LILAC)),
                ("selected", ("#332e48", "#49405e")),
                ("focus", (CARD, LILAC)),
                ("active", (CARD, EDGE)),
            ],
        )
        self.label_layout("Nav.TRadiobutton", tab, "Radiobutton")
        s.configure(
            "Nav.TRadiobutton",
            padding=(15, 6),
            font=(FONT, 11, "bold"),
            background=HEADER,
            foreground=MUTED,
        )
        s.map("Nav.TRadiobutton", foreground=[("selected", "#e7dfff")])
        s.configure(
            "Target.TMenubutton",
            font=(FONT, 28, "bold"),
            padding=(0, 0),
            background=FEATURE,
            foreground=FG,
            borderwidth=0,
            arrowsize=6,
            arrowpadding=(6, 0),
            arrowcolor=LILAC,
            anchor="w",
            relief="flat",
        )
        s.map(
            "Target.TMenubutton",
            background=[("active", "#343149")],
            foreground=[("disabled", FG)],
            focuscolor=[("focus", LILAC)],
        )
        s.configure(
            "Launcher.Horizontal.TProgressbar",
            background=MINT,
            troughcolor=EDGE,
            bordercolor=EDGE,
            lightcolor=MINT,
            darkcolor=MINT,
            borderwidth=0,
        )

    def label_layout(self, key, surface, widget):
        label = (widget + ".label", {"sticky": "nswe"})
        padding = (widget + ".padding", {"sticky": "nswe", "children": [label]})
        self.style.layout(key, [(surface, {"sticky": "nswe", "children": [padding]})])

    def surface(self, name, radius, normal, states=()):
        # Tk tiles the middle. A wide solid center keeps large panels cheap to repaint.
        r = max(2, round(radius * self.scale))

        def tile(colors):
            key = (r, colors)
            if key not in self.images:
                size = 2 * (r + 1) + 32
                image = tk.PhotoImage(master=self.root, width=size, height=size)
                fill, border = colors
                for y in range(size):
                    dy = max(r - y, y - (size - r - 1), 0)
                    inset = r - round(math.sqrt(r * r - dy * dy))
                    image.put(border, to=(inset, y, size - inset, y + 1))
                    if 0 < y < size - 1:
                        inner = r - round(math.sqrt(max(0, (r - 1) ** 2 - dy * dy)))
                        image.put(fill, to=(inner, y, size - inner, y + 1))
                self.images[key] = image
            return self.images[key]

        element = "launcher." + name
        self.style.element_create(
            element,
            "image",
            tile(normal),
            *[(*state[:-1], tile(state[-1])) for state in states],
            border=r + 1,
            width=2 * r + 3,
            height=2 * r + 3,
            padding=0,
            sticky="nswe",
        )
        return element
