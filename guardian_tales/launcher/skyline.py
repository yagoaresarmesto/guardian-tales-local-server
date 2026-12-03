# SPDX-License-Identifier: Apache-2.0
"""Launcher sky and optional Heavenhold artwork from the installed content."""

import tkinter as tk
from io import BytesIO

from guardian_tales.content.reference import ReferenceData
from guardian_tales.panel_common.artwork import Atlas

ISLAND = Atlas("ui/backgrounds/heavenhold", "heavenhold")


def island_image(content):
    from PIL import Image

    references = ReferenceData(content / "reference")

    def sprite(name, width):
        with Image.open(BytesIO(ISLAND.read(references, frame=name))) as frame:
            art = frame.crop(frame.getbbox())
            height = round(art.height * width / art.width)
            return art.resize((width, height), Image.Resampling.LANCZOS)

    land = sprite("bg_grid", 204)
    tower = sprite("bg_tower", 55)
    image = Image.new("RGBA", (land.width, land.height + 23))
    image.alpha_composite(land, (0, 23))
    image.alpha_composite(tower, (105, 0))
    output = BytesIO()
    image.save(output, "PNG")
    return output.getvalue()


class Skyline(tk.Canvas):
    def __init__(self, parent, font):
        super().__init__(parent, height=184, width=1, bg="#192239", highlightthickness=0)
        self.font = font
        self.island = None
        self.status = ""
        self.status_color = "#ffc96a"
        self.bind("<Configure>", self.draw)

    def set_island(self, data):
        self.island = tk.PhotoImage(master=self, data=data)
        self.draw()

    def set_status(self, text, color):
        if (self.status, self.status_color) != (text, color):
            self.status, self.status_color = text, color
            self.itemconfigure("status", text=text)
            self.itemconfigure("light", fill=color)

    def draw(self, event=None):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 2:
            return
        self.delete("all")
        left, right = (19, 26, 47), (79, 100, 145)
        for i in range(80):
            color = "#%02x%02x%02x" % tuple(
                round(a + (b - a) * i / 79) for a, b in zip(left, right)
            )
            self.create_rectangle(i * w / 80, 0, (i + 1) * w / 80 + 1, h, fill=color, outline="")
        moon_x, moon_y = int(w * 0.85), int(h * 0.27)
        for radius, color in ((25, "#5e7095"), (20, "#7786a6"), (16, "#c8d1df")):
            self.create_oval(
                moon_x - radius,
                moon_y - radius,
                moon_x + radius,
                moon_y + radius,
                fill=color,
                outline="",
            )
        # Distant ridgelines sit behind the local sprite, including before the first import.
        for color, ridge in (
            (
                "#394b70",
                (
                    (0.32, 1),
                    (0.48, 0.83),
                    (0.54, 0.87),
                    (0.69, 0.45),
                    (0.74, 0.58),
                    (0.80, 0.43),
                    (0.91, 0.70),
                    (1, 0.46),
                ),
            ),
            (
                "#2c3b59",
                (
                    (0.37, 1),
                    (0.55, 0.93),
                    (0.65, 0.73),
                    (0.73, 0.85),
                    (0.83, 0.63),
                    (0.89, 0.73),
                    (1, 0.54),
                ),
            ),
        ):
            points = [v for x, y in ridge for v in (x * w, y * h)]
            self.create_polygon(*points, w, h, fill=color, outline="")
        for x, y, r in (
            (0.39, 0.23, 1),
            (0.43, 0.48, 1),
            (0.49, 0.15, 2),
            (0.55, 0.32, 1),
            (0.59, 0.53, 2),
            (0.64, 0.12, 1),
            (0.73, 0.24, 1),
            (0.80, 0.10, 2),
            (0.87, 0.41, 1),
            (0.92, 0.16, 2),
            (0.96, 0.50, 1),
        ):
            px, py = round(x * w), round(y * h)
            self.create_line(px - r * 2, py, px + r * 2, py, fill="#a9c5e1")
            self.create_line(px, py - r * 2, px, py + r * 2, fill="#a9c5e1")
        if self.island:
            self.create_image(w * 0.76, h * 0.50, image=self.island)
        self.create_rectangle(30, 38, 53, 41, fill="#ffc96a", outline="")
        self.create_text(
            64, 39, anchor="w", text="LOCAL LAUNCHER", font=(self.font, 10, "bold"), fill="#ffda94"
        )
        self.create_text(
            28, 85, anchor="w", text="Guardian Tales", font=(self.font, 33, "bold"), fill="#f7f5f0"
        )
        self.create_oval(31, 130, 39, 138, fill=self.status_color, outline="", tags="light")
        self.create_text(
            49,
            134,
            anchor="w",
            text=self.status,
            font=(self.font, 11),
            fill="#e1e9f4",
            tags="status",
        )
