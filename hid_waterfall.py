#!/usr/bin/env python3
"""Graphical live waterfall for 64-byte HID reports read from stdin.

Usage (the dumper alone needs root):
  sudo usbhid-dump -m 054c:0ce6 -i 3 -e stream -t 0 | python3 hid_waterfall.py
"""
from __future__ import annotations

import math
import json
import queue
import re
import sys
import threading
import tkinter as tk
from collections import deque


STREAM = re.compile(r"\bSTREAM\s+(\d+\.\d+)")
HEX = re.compile(r"\b[0-9A-Fa-f]{2}\b")
DEFAULT_COLS, CELL, HISTORY = 64, 14, 340


def read_usbhid_dump(out: queue.Queue[list[int] | None], cols: int) -> None:
    current: list[int] = []
    active = False
    for line in sys.stdin:
        if STREAM.search(line):
            if active and len(current) == cols:
                out.put(current)
            current, active = [], True
        elif active:
            current.extend(int(v, 16) for v in HEX.findall(line))
    out.put(None)


def read_packetry_json(out: queue.Queue[list[int] | None], direction: str, cols: int) -> None:
    """Read the JSON Lines stream emitted by the Packetry Cynthion bridge."""
    for line in sys.stdin:
        try:
            event = json.loads(line)
            if event.get("type") != "hid_report":
                continue
            if event.get("direction") != direction:
                continue
            data = bytes.fromhex(event["data"])
            if len(data) == cols:
                out.put(list(data))
        except (ValueError, KeyError, TypeError, json.JSONDecodeError):
            # Packetry can also write informational lines to stdout; ignore them.
            continue
    out.put(None)


def load_profile(path: str) -> list[dict[str, int | str]]:
    """Load fixed-length Packetry routes from a bridge JSON profile."""
    with open(path, encoding="utf-8") as profile_file:
        profile = json.load(profile_file)
    routes: list[dict[str, int | str]] = []
    for report in profile.get("reports", []):
        minimum, maximum = int(report["min_length"]), int(report["max_length"])
        if minimum != maximum:
            raise ValueError(f"{path}: chaque rapport doit avoir une taille fixe")
        if not 1 <= minimum <= 128 or report["direction"] not in ("in", "out"):
            raise ValueError(f"{path}: rapport invalide")
        endpoint = int(report["endpoint"])
        direction = str(report["direction"])
        routes.append({"endpoint": endpoint, "direction": direction, "bytes": minimum,
                       "title": str(report.get("title", f"HID {direction.upper()} · EP{endpoint} · {minimum} octets"))})
    if not routes:
        raise ValueError(f"{path}: aucun rapport dans reports")
    return routes


def read_packetry_profile(outputs: list[tuple[dict[str, int | str], queue.Queue[list[int] | None]]]) -> None:
    """Dispatch Packetry JSON Lines to one queue per configured report route."""
    for line in sys.stdin:
        try:
            event = json.loads(line)
            if event.get("type") != "hid_report":
                continue
            data = bytes.fromhex(event["data"])
            for route, out in outputs:
                if (event.get("endpoint") == route["endpoint"]
                        and event.get("direction") == route["direction"]
                        and len(data) == route["bytes"]):
                    out.put(list(data))
        except (ValueError, KeyError, TypeError, json.JSONDecodeError):
            continue
    for _, out in outputs:
        out.put(None)


def blend(heat: float, noisy: bool) -> str:
    """Dark blue at rest, cyan/yellow/red for increasingly recent changes."""
    if noisy:
        return "#20242b"
    heat = max(0.0, min(1.0, heat))
    if heat < .35:
        return "#%02x%02x%02x" % (8, int(28 + heat * 80), int(55 + heat * 170))
    if heat < .70:
        t = (heat - .35) / .35
        return "#%02x%02x%02x" % (int(0 + 245 * t), int(110 + 115 * t), int(150 - 115 * t))
    t = (heat - .70) / .30
    return "#%02x%02x%02x" % (255, int(225 - 160 * t), int(35 - 25 * t))


class Waterfall(tk.Toplevel):
    def __init__(self, master: tk.Tk, incoming: queue.Queue[list[int] | None],
                 direction: str, cols: int, title: str) -> None:
        super().__init__(master)
        self.direction = direction
        self.cols = cols
        self.title(f"{title} — waterfall")
        self.resizable(False, False)
        self.incoming = incoming
        self.reports: deque[list[int]] = deque(maxlen=160)
        self.previous: list[int] | None = None
        self.age = [999] * self.cols
        self.pending = [0.0] * self.cols
        self.manual_mask: set[int] = set()
        self.paused = False
        self.eof = False
        self.threshold = tk.DoubleVar(value=.75)
        self.mask_noisy = tk.BooleanVar(value=True)
        self.status = tk.StringVar(value=f"En attente de rapports HID {direction.upper()}…")
        self._build()
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.after(30, self.tick)

    def close(self) -> None:
        root = self.master
        self.destroy()
        if not root.winfo_children():
            root.destroy()

    def _build(self) -> None:
        toolbar = tk.Frame(self, padx=8, pady=6)
        toolbar.pack(fill="x")
        tk.Button(toolbar, text="Pause", command=self.toggle_pause).pack(side="left")
        tk.Button(toolbar, text="Effacer", command=self.clear).pack(side="left", padx=(6, 18))
        tk.Label(toolbar, text="Masquer bruit ≥").pack(side="left")
        tk.Scale(toolbar, from_=0, to=1, resolution=.05, variable=self.threshold,
                 orient="horizontal", length=150, showvalue=True).pack(side="left")
        tk.Checkbutton(toolbar, text="actif", variable=self.mask_noisy).pack(side="left")
        tk.Label(self, textvariable=self.status, anchor="w", padx=8).pack(fill="x")
        self.values = tk.Canvas(self, width=self.cols * CELL, height=56, bg="#10151c", highlightthickness=0)
        self.values.pack(padx=8, pady=(5, 2))
        self.canvas = tk.Canvas(self, width=self.cols * CELL, height=HISTORY, bg="#07101b", highlightthickness=0)
        self.canvas.pack(padx=8, pady=(0, 8))
        self.values.bind("<Button-1>", self.toggle_column)
        self.canvas.bind("<Button-1>", self.toggle_column)
        for offset in range(self.cols):
            x = offset * CELL
            self.values.create_text(x + CELL / 2, 9, text=f"{offset:02d}", fill="#9aa7b5", font=("TkFixedFont", 7), tags=(f"label{offset}",))
            self.values.create_rectangle(x + 1, 17, x + CELL - 1, 54, fill="#10263b", outline="#263444", tags=(f"box{offset}",))
            self.values.create_text(x + CELL / 2, 29, text="--", fill="white", font=("TkFixedFont", 8, "bold"), tags=(f"value{offset}",))
            self.values.create_text(x + CELL / 2, 44, text="0%", fill="#dbe7ef", font=("TkFixedFont", 6), tags=(f"rate{offset}",))
            if offset % 8 == 0:
                self.canvas.create_line(x, 0, x, HISTORY, fill="#173047", tags="grid")

    def toggle_pause(self) -> None:
        self.paused = not self.paused

    def clear(self) -> None:
        self.reports.clear(); self.previous = None; self.age = [999] * self.cols
        self.pending = [0.0] * self.cols; self.canvas.delete("waterfall")

    def toggle_column(self, event: tk.Event) -> None:
        """Click a byte column to grey it out independently of auto-masking."""
        offset = int(event.x // CELL)
        if not 0 <= offset < self.cols:
            return
        if offset in self.manual_mask:
            self.manual_mask.remove(offset)
        else:
            self.manual_mask.add(offset)
        self.refresh_manual_masks()

    def refresh_manual_masks(self) -> None:
        self.canvas.delete("manual-mask")
        for offset in self.manual_mask:
            x = offset * CELL
            self.canvas.create_rectangle(x, 0, x + CELL, HISTORY, fill="#717780",
                                         outline="", stipple="gray50", tags="manual-mask")

    def rates(self) -> list[float]:
        if len(self.reports) < 2:
            return [0.0] * self.cols
        return [sum(a[i] != b[i] for a, b in zip(self.reports, list(self.reports)[1:])) / (len(self.reports) - 1) for i in range(self.cols)]

    def accept(self, report: list[int]) -> None:
        if self.previous is not None:
            for i, (old, new) in enumerate(zip(self.previous, report)):
                changed = (old ^ new).bit_count()
                if changed:
                    self.age[i] = 0
                    self.pending[i] = max(self.pending[i], changed / 8)
                else:
                    self.age[i] += 1
        self.previous = report
        self.reports.append(report)

    def draw(self) -> None:
        if not self.reports:
            return
        rates = self.rates(); report = self.reports[-1]; threshold = self.threshold.get()
        # Newest report starts at the top; history falls downward like SDR waterfall.
        self.canvas.move("waterfall", 0, 1)
        for item in self.canvas.find_overlapping(0, HISTORY - 1, self.cols * CELL, HISTORY + 2):
            if "waterfall" in self.canvas.gettags(item):
                self.canvas.delete(item)
        for i, value in enumerate(report):
            noisy = i in self.manual_mask or (self.mask_noisy.get() and rates[i] >= threshold)
            decay = math.exp(-self.age[i] / 18) if self.age[i] < 999 else 0
            heat = max(self.pending[i], decay)
            color = blend(heat, noisy)
            x = i * CELL
            self.canvas.create_rectangle(x, 0, x + CELL, 1, fill=color, outline=color, tags="waterfall")
            box = "#20242b" if noisy else blend(min(1, rates[i] * 1.7), False)
            self.values.itemconfigure(f"box{i}", fill=box)
            self.values.itemconfigure(f"value{i}", text="--" if noisy else f"{value:02X}")
            self.values.itemconfigure(f"rate{i}", text=f"{rates[i]*100:.0f}%")
            self.pending[i] = 0.0
        self.status.set(f"{len(self.reports)} rapports HID {self.direction.upper()} (fenêtre glissante) — chaque ligne = changements récents ; rouge = changement très récent")
        self.refresh_manual_masks()

    def advance_frame(self) -> None:
        """Let the visual history fall at a constant rate, like an SDR waterfall."""
        for i, age in enumerate(self.age):
            if age < 999:
                self.age[i] = age + 1

    def tick(self) -> None:
        received = 0
        try:
            while received < 80:
                item = self.incoming.get_nowait()
                if item is None:
                    self.eof = True; break
                if not self.paused:
                    self.accept(item)
                received += 1
        except queue.Empty:
            pass
        # The waterfall has its own clock: it continues to fall even when the
        # HID device is quiet, rather than freezing on the last report.
        if not self.paused and self.reports:
            self.draw()
            self.advance_frame()
        if self.eof:
            self.status.set("Flux terminé — ferme la fenêtre quand tu as fini d’observer.")
        self.after(30, self.tick)


def main() -> None:
    import argparse
    parser = argparse.ArgumentParser(description="Waterfall graphique de changements pour un flux HID.")
    parser.add_argument("--bytes", type=int, default=DEFAULT_COLS, help="taille fixe des rapports HID (défaut : 64)")
    parser.add_argument("--source", choices=("usbhid-dump", "packetry-json"), default="usbhid-dump",
                        help="format lu sur stdin (défaut : usbhid-dump)")
    parser.add_argument("--direction", choices=("in", "out"), default="in",
                        help="direction HID du bridge Packetry (défaut : in)")
    parser.add_argument("--profile", help="profil Packetry JSON : ouvre un waterfall par entrée reports[]")
    args = parser.parse_args()
    if not 1 <= args.bytes <= 128:
        parser.error("--bytes doit être compris entre 1 et 128")
    root = tk.Tk()
    root.withdraw()
    if args.profile:
        if args.source != "packetry-json":
            parser.error("--profile nécessite --source packetry-json")
        try:
            routes = load_profile(args.profile)
        except (OSError, ValueError, json.JSONDecodeError) as error:
            parser.error(str(error))
        outputs = [(route, queue.Queue()) for route in routes]
        for route, incoming in outputs:
            Waterfall(root, incoming, str(route["direction"]), int(route["bytes"]), str(route["title"]))
        threading.Thread(target=read_packetry_profile, args=(outputs,), daemon=True).start()
    else:
        incoming: queue.Queue[list[int] | None] = queue.Queue()
        if args.source == "packetry-json":
            threading.Thread(target=read_packetry_json, args=(incoming, args.direction, args.bytes), daemon=True).start()
        else:
            threading.Thread(target=read_usbhid_dump, args=(incoming, args.bytes), daemon=True).start()
        Waterfall(root, incoming, args.direction, args.bytes, f"HID {args.direction.upper()} · {args.bytes} octets")
    root.mainloop()


if __name__ == "__main__":
    main()
