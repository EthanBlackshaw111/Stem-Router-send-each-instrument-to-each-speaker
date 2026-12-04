"""
Stem Router - send each instrument of a song to the speaker you choose.

1. Open a song  -> Demucs splits it into stems (vocals, drums, bass, guitar, piano, other)
   or Open a folder of ready-made stems (WAV/FLAC, all at the same sample rate).
2. Say how many speakers you have, name them, pick the output device + channel for each.
3. Tick which instruments play through which speaker (a routing matrix, so one
   instrument can feed several speakers and one speaker can play several instruments).
4. Play.
"""
import json
import subprocess
import sys
import threading
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import numpy as np
import sounddevice as sd
import soundfile as sf

CACHE = Path.home() / "StemRouter" / "separated"
MODEL = "htdemucs_6s"  # vocals, drums, bass, guitar, piano, other
SOURCES = ["Mono", "Left", "Right"]
AUDIO_EXT = ("*.wav", "*.flac")


# --------------------------------------------------------------------------- helpers
def output_devices():
    apis = sd.query_hostapis()
    out = []
    for i, d in enumerate(sd.query_devices()):
        if d["max_output_channels"] > 0:
            out.append(f"{i}: {d['name']} [{apis[d['hostapi']]['name']}] ({d['max_output_channels']}ch)")
    return out


def separate(song_path):
    """Split a song into stems with Demucs. Returns the folder holding the stem files."""
    folder = CACHE / MODEL / Path(song_path).stem
    if folder.exists() and any(folder.glob("*.wav")):
        return folder  # already done
    CACHE.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "demucs", "-n", MODEL, "-o", str(CACHE), str(song_path)]
    flags = 0x08000000 if sys.platform == "win32" else 0  # no console window
    proc = subprocess.run(cmd, capture_output=True, text=True, creationflags=flags)
    if proc.returncode != 0:
        raise RuntimeError("Demucs failed:\n" + proc.stderr[-1500:])
    return folder


def _slice(data, a, b):
    """data[a:b] but zero-padded where a/b fall outside the track."""
    out = np.zeros((b - a, 2), np.float32)
    lo, hi = max(a, 0), min(b, len(data))
    if hi > lo:
        out[lo - a:hi - a] = data[lo:hi]
    return out


# --------------------------------------------------------------------------- engine
class Engine:
    def __init__(self):
        self.stems = {}       # name -> (N, 2) float32
        self.sr = 44100
        self.length = 0
        self.stem_gain = {}   # name -> float
        self.routing = {}     # (stem, speaker_index) -> bool
        self.speakers = []    # dicts: name, device, channel, source, volume, delay
        self.streams = []
        self.pos = {}         # device index -> current sample position
        self.first = None
        self.done = False

    def load_stems(self, folder):
        files = []
        for pat in AUDIO_EXT:
            files += sorted(Path(folder).glob(pat))
        if not files:
            raise ValueError("No WAV or FLAC files found in that folder.")
        stems, sr = {}, None
        for f in files:
            data, s = sf.read(str(f), dtype="float32", always_2d=True)
            if data.shape[1] == 1:
                data = np.repeat(data, 2, axis=1)
            data = data[:, :2]
            if sr is None:
                sr = s
            elif s != sr:
                raise ValueError(f"{f.name} is {s} Hz but the others are {sr} Hz. Resample them to match.")
            stems[f.stem] = data
        n = max(len(d) for d in stems.values())
        for k, d in stems.items():
            if len(d) < n:
                stems[k] = np.pad(d, ((0, n - len(d)), (0, 0)))
        self.stop()
        self.stems, self.sr, self.length = stems, sr, n

    def position(self):
        return self.pos.get(self.first, 0)

    def start(self, start_pos=0):
        self.stop()
        if not self.speakers:
            raise RuntimeError("No speakers configured.")
        groups = {}
        for i, sp in enumerate(self.speakers):
            groups.setdefault(int(sp["device"].split(":")[0]), []).append(i)
        apis = sd.query_hostapis()
        self.done = False
        streams = []
        try:
            for dev, idxs in groups.items():
                info = sd.query_devices(dev)
                nch = max(self.speakers[i]["channel"] for i in idxs)
                if nch > info["max_output_channels"]:
                    raise RuntimeError(f"{info['name']} only has {info['max_output_channels']} output channel(s), "
                                       f"but a speaker is set to channel {nch}.")
                extra = None
                if "WASAPI" in apis[info["hostapi"]]["name"]:
                    extra = sd.WasapiSettings(auto_convert=True)
                self.pos[dev] = start_pos
                streams.append(sd.OutputStream(device=dev, samplerate=self.sr, channels=nch,
                                               dtype="float32", latency="high", extra_settings=extra,
                                               callback=self._callback(dev, idxs)))
        except Exception:
            for s in streams:
                s.close()
            raise
        self.streams = streams
        self.first = next(iter(groups))
        for s in streams:
            s.start()

    def stop(self):
        for s in self.streams:
            try:
                s.stop()
                s.close()
            except Exception:
                pass
        self.streams = []

    def _callback(self, dev, idxs):
        def cb(outdata, frames, time_info, status):
            outdata.fill(0)
            p = self.pos[dev]
            spk = self.speakers
            max_delay = max(int(s["delay"] * self.sr / 1000) for s in spk)
            if p >= self.length + max_delay:
                self.done = True
                raise sd.CallbackStop
            for i in idxs:
                sp = spk[i]
                col = sp["channel"] - 1
                if col >= outdata.shape[1]:
                    continue
                a = p - int(sp["delay"] * self.sr / 1000)
                acc = np.zeros(frames, np.float32)
                for stem, data in self.stems.items():
                    g = self.stem_gain.get(stem, 1.0)
                    if g <= 0 or not self.routing.get((stem, i), True):
                        continue
                    blk = _slice(data, a, a + frames)
                    if sp["source"] == "Left":
                        x = blk[:, 0]
                    elif sp["source"] == "Right":
                        x = blk[:, 1]
                    else:
                        x = blk.mean(axis=1)
                    acc += g * x
                outdata[:, col] = np.clip(acc * sp["volume"], -1.0, 1.0)
            self.pos[dev] = p + frames
        return cb


# --------------------------------------------------------------------------- GUI
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Stem Router")
        self.geometry("1050x700")
        self.engine = Engine()
        self.devices = output_devices()
        self.rows, self.route_vars, self.gain_vars = [], {}, {}
        self.state, self.paused_at = "stopped", 0
        self._build_top()
        self._build_speakers()
        self._build_matrix()
        self.set_speaker_count(2)
        self.after(200, self.tick)

    # ---- layout
    def _build_top(self):
        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=8, pady=6)
        for text, cmd in [("Open song...", self.open_song), ("Open stems folder...", self.open_stems),
                          ("Play / Pause", self.toggle), ("Stop", self.stop),
                          ("Save setup", self.save_cfg), ("Load setup", self.load_cfg)]:
            ttk.Button(bar, text=text, command=cmd).pack(side="left", padx=3)
        self.status = tk.StringVar(value="Open a song or a folder of stems to begin.")
        ttk.Label(self, textvariable=self.status).pack(fill="x", padx=10)
        self.seek = tk.DoubleVar(value=0)
        self.seek_bar = ttk.Scale(self, from_=0, to=1, variable=self.seek)
        self.seek_bar.pack(fill="x", padx=10, pady=4)
        self.seek_bar.bind("<ButtonRelease-1>", self.on_seek)

    def _build_speakers(self):
        box = ttk.LabelFrame(self, text="1. Your speakers")
        box.pack(fill="x", padx=8, pady=4)
        top = ttk.Frame(box)
        top.pack(fill="x", padx=6, pady=4)
        ttk.Label(top, text="How many speakers?").pack(side="left")
        self.count = tk.IntVar(value=2)
        ttk.Spinbox(top, from_=1, to=16, width=4, textvariable=self.count,
                    command=lambda: self.set_speaker_count(self.count.get())).pack(side="left", padx=6)
        ttk.Label(top, text="(Delay compensates for devices that play late, e.g. Bluetooth.)").pack(side="left", padx=10)
        self.grid_frame = ttk.Frame(box)
        self.grid_frame.pack(fill="x", padx=6, pady=4)

    def _build_matrix(self):
        box = ttk.LabelFrame(self, text="2. Which instrument plays where")
        box.pack(fill="both", expand=True, padx=8, pady=4)
        self.matrix = ttk.Frame(box)
        self.matrix.pack(fill="both", expand=True, padx=6, pady=6)

    # ---- speakers
    def default_row(self, i):
        idx = sd.default.device[1]
        dev = next((d for d in self.devices if d.startswith(f"{idx}:")), self.devices[0] if self.devices else "")
        return dict(name=f"Speaker {i + 1}", device=dev, channel=i + 1,
                    source=["Left", "Right"][i] if i < 2 else "Mono", volume=1.0, delay=0)

    def set_speaker_count(self, n, saved=None):
        self.stop()
        old = saved if saved is not None else [dict(s) for s in self.engine.speakers]
        for w in self.grid_frame.winfo_children():
            w.destroy()
        self.rows = []
        for c, h in enumerate(["Name", "Output device", "Ch", "Source", "Volume", "Delay (ms)"]):
            ttk.Label(self.grid_frame, text=h).grid(row=0, column=c, padx=3, sticky="w")
        for i in range(n):
            v = old[i] if i < len(old) else self.default_row(i)
            if v["device"] not in self.devices:
                v["device"] = self.default_row(i)["device"]
            r = dict(name=tk.StringVar(value=v["name"]), device=tk.StringVar(value=v["device"]),
                     channel=tk.StringVar(value=str(v["channel"])), source=tk.StringVar(value=v["source"]),
                     vol=tk.DoubleVar(value=v["volume"]), delay=tk.StringVar(value=str(v["delay"])))
            e = ttk.Entry(self.grid_frame, textvariable=r["name"], width=16)
            e.grid(row=i + 1, column=0, padx=3, pady=2)
            e.bind("<FocusOut>", lambda ev: self.rebuild_matrix())
            e.bind("<Return>", lambda ev: self.rebuild_matrix())
            cb = ttk.Combobox(self.grid_frame, values=self.devices, textvariable=r["device"],
                              width=48, state="readonly")
            cb.grid(row=i + 1, column=1, padx=3)
            cb.bind("<<ComboboxSelected>>", lambda ev: self.stop())
            ttk.Spinbox(self.grid_frame, from_=1, to=32, width=4, textvariable=r["channel"]).grid(row=i + 1, column=2)
            ttk.Combobox(self.grid_frame, values=SOURCES, textvariable=r["source"], width=7,
                         state="readonly").grid(row=i + 1, column=3, padx=3)
            ttk.Scale(self.grid_frame, from_=0, to=1.5, variable=r["vol"], length=110).grid(row=i + 1, column=4, padx=3)
            ttk.Entry(self.grid_frame, textvariable=r["delay"], width=6).grid(row=i + 1, column=5, padx=3)
            for k in ("device", "channel", "source", "vol", "delay"):
                r[k].trace_add("write", self.sync)
            self.rows.append(r)
        self.count.set(n)
        self.rebuild_matrix()

    def sync(self, *_):
        speakers = []
        for r in self.rows:
            try:
                speakers.append(dict(name=r["name"].get(), device=r["device"].get(),
                                     channel=max(1, int(r["channel"].get())), source=r["source"].get(),
                                     volume=r["vol"].get(), delay=max(0.0, float(r["delay"].get()))))
            except (ValueError, tk.TclError):
                return  # half-typed value; try again on next change
        self.engine.speakers = speakers
        self.engine.routing = {k: v.get() for k, v in self.route_vars.items()}
        self.engine.stem_gain = {k: v.get() for k, v in self.gain_vars.items()}

    # ---- routing matrix
    def rebuild_matrix(self):
        self.sync()
        for w in self.matrix.winfo_children():
            w.destroy()
        names = [s["name"] for s in self.engine.speakers]
        ttk.Label(self.matrix, text="Instrument").grid(row=0, column=0, padx=6, sticky="w")
        ttk.Label(self.matrix, text="Level").grid(row=0, column=1, padx=6)
        for j, nm in enumerate(names):
            ttk.Label(self.matrix, text=nm).grid(row=0, column=j + 2, padx=8)
        for i, stem in enumerate(self.engine.stems):
            ttk.Label(self.matrix, text=stem.title()).grid(row=i + 1, column=0, padx=6, sticky="w")
            gv = self.gain_vars.setdefault(stem, tk.DoubleVar(value=1.0))
            ttk.Scale(self.matrix, from_=0, to=1.5, variable=gv, length=100,
                      command=self.sync).grid(row=i + 1, column=1, padx=6)
            for j in range(len(names)):
                var = self.route_vars.setdefault((stem, j), tk.BooleanVar(value=True))
                ttk.Checkbutton(self.matrix, variable=var, command=self.sync).grid(row=i + 1, column=j + 2)
        if not self.engine.stems:
            ttk.Label(self.matrix, text="Nothing loaded yet.").grid(row=1, column=0, columnspan=4, pady=10)
        self.sync()

    # ---- loading
    def open_song(self):
        p = filedialog.askopenfilename(filetypes=[("Audio", "*.mp3 *.wav *.flac *.m4a *.ogg")])
        if not p:
            return
        self.stop()
        self.status.set("Separating into stems... the first time takes a few minutes. Cached afterwards.")

        def work():
            try:
                folder = separate(p)
                self.after(0, lambda: self.load_folder(folder))
            except Exception as ex:
                msg = str(ex)
                self.after(0, lambda m=msg: (self.status.set("Separation failed."),
                                             messagebox.showerror("Separation failed", m)))
        threading.Thread(target=work, daemon=True).start()

    def open_stems(self):
        folder = filedialog.askdirectory()
        if folder:
            self.load_folder(folder)

    def load_folder(self, folder):
        try:
            self.engine.load_stems(folder)
        except Exception as ex:
            messagebox.showerror("Could not load stems", str(ex))
            return
        self.state, self.paused_at = "stopped", 0
        self.seek_bar.configure(to=max(1, self.engine.length / self.engine.sr))
        self.rebuild_matrix()
        self.status.set("Loaded stems: " + ", ".join(self.engine.stems))

    # ---- transport
    def toggle(self):
        if not self.engine.stems:
            messagebox.showinfo("Nothing loaded", "Open a song or a stems folder first.")
            return
        if self.state == "playing":
            self.paused_at = self.engine.position()
            self.engine.stop()
            self.state = "paused"
        else:
            self.start_at(self.paused_at if self.state == "paused" else 0)

    def start_at(self, pos):
        self.sync()
        try:
            self.engine.start(pos)
            self.state = "playing"
        except Exception as ex:
            self.state = "stopped"
            messagebox.showerror("Audio error", str(ex))

    def stop(self):
        self.engine.stop()
        self.state, self.paused_at = "stopped", 0
        self.seek.set(0)

    def on_seek(self, _):
        pos = int(self.seek.get() * self.engine.sr)
        if self.state == "playing":
            self.start_at(pos)
        else:
            self.paused_at, self.state = pos, "paused"

    def tick(self):
        if self.state == "playing":
            if self.engine.done:
                self.stop()
                self.status.set("Finished.")
            else:
                self.seek.set(self.engine.position() / self.engine.sr)
        self.after(200, self.tick)

    # ---- save / load setup
    def save_cfg(self):
        self.sync()
        path = filedialog.asksaveasfilename(defaultextension=".json", initialfile="setup.json")
        if not path:
            return
        cfg = {"speakers": self.engine.speakers,
               "routing": {f"{s}|{i}": v for (s, i), v in self.engine.routing.items()},
               "gain": self.engine.stem_gain}
        Path(path).write_text(json.dumps(cfg, indent=2))

    def load_cfg(self):
        path = filedialog.askopenfilename(filetypes=[("Setup", "*.json")])
        if not path:
            return
        cfg = json.loads(Path(path).read_text())
        for key, val in cfg.get("routing", {}).items():
            stem, i = key.rsplit("|", 1)
            self.route_vars[(stem, int(i))] = tk.BooleanVar(value=val)
        for stem, g in cfg.get("gain", {}).items():
            self.gain_vars[stem] = tk.DoubleVar(value=g)
        self.set_speaker_count(len(cfg["speakers"]), saved=cfg["speakers"])


if __name__ == "__main__":
    App().mainloop()
