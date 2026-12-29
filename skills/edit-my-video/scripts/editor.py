#!/usr/bin/env python3
"""The editor on your own computer. Nothing to install with pip, nothing is sent anywhere.

  editor.py open  VIDEO                 prepare the video, start the editor, open it in the browser
  editor.py state VIDEO                 what is in the edit right now, with word numbers
  editor.py do    VIDEO '{"op": ...}'   one change, or a list of changes (see SKILL.md)
  editor.py stop  VIDEO                 stop the editor
"""
import array, hashlib, json, math, mimetypes, operator, os, re, secrets, shutil, subprocess, sys, threading, time, urllib.parse, urllib.request, wave, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
UI = Path(__file__).resolve().parent.parent / "editor"
NOWIN = {"creationflags": 0x08000000} if os.name == "nt" else {}
FACE = .40                                          # zooms move towards this height of the picture

def stop(m): sys.exit("STOP: " + m)
class Oops(Exception): pass
def tool(name):
    exe = ".exe" if os.name == "nt" else ""; e = os.environ.get(name.upper())
    for c in [e, shutil.which(name)] + [f"{d}/{name}{exe}" for d in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin")]:
        if c and Path(c).exists(): return str(c)
def run(*a, cwd=None):
    r = subprocess.run([str(x) for x in a], cwd=cwd, capture_output=True, stdin=subprocess.DEVNULL, **NOWIN)
    if r.returncode: raise Oops(f"{Path(str(a[0])).name} failed: {r.stderr.decode(errors='replace')[-700:]}")
    return r
def ff(*a, cwd=None): return run(tool("ffmpeg"), "-nostdin", "-v", "error", "-y", *a, cwd=cwd)
def norm(t): return re.sub(r"[^\w]", "", t.lower())
def folder(video): return video.with_name(video.stem + "-edit")
def write(p, d): t = p.with_name(p.name + ".new"); t.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8"); os.replace(t, p)

# ---------- getting the video ready ----------
def probe(p):
    j = json.loads(run(tool("ffprobe"), "-v", "error", "-show_streams", "-show_format", "-of", "json", p).stdout)
    v = next((s for s in j["streams"] if s["codec_type"] == "video"), None)
    if not v: raise Oops("there is no picture in this file")
    if not any(s["codec_type"] == "audio" for s in j["streams"]): raise Oops("there is no sound in this file, and the editor works with what is said")
    return v, float(j["format"]["duration"])

def pcm(p, rate, ch=1):
    a = array.array("h"); a.frombytes(ff("-i", p, "-vn", "-ac", ch, "-ar", rate, "-f", "s16le", "-").stdout)
    if sys.byteorder == "big": a.byteswap()
    return a

def steady(v, fps, say=print):
    """The picture steps for every video that comes in: even speed, normal colors, at most 1080 on the short side."""
    vf = [f"fps={fps}"]
    if v.get("color_transfer") in ("smpte2084", "arib-std-b67"):
        if " zscale " in run(tool("ffmpeg"), "-hide_banner", "-filters").stdout.decode(): vf.append("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv")
        else: say("NOTE: this is an HDR video and this ffmpeg can't convert it, so the colors may look pale")
    vf += ["scale='if(gt(iw,ih),-2,min(iw,1080))':'if(gt(iw,ih),min(ih,1080),-2)'", "setsar=1", "format=yuv420p"]
    return ",".join(vf)

def prepare(video, work, say=print):
    """A steady copy to work with. The original is only read."""
    v, dur = probe(video); a, b = map(int, v["avg_frame_rate"].split("/")); fps = min([24, 25, 30, 50, 60], key=lambda x: abs(x - a/max(b, 1)))
    say("Making a working copy ..."); ff("-i", video, "-map", "0:v:0", "-map", "0:a:0", "-vf", steady(v, fps, say), "-af", "aresample=48000:async=1:first_pts=0", "-ac", "2", "-c:v", "libx264", "-crf", "15", "-preset", "veryfast", "-g", str(fps//2), "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart", work/"base.mp4")
    b, dur = probe(work/"base.mp4"); frames = int(b.get("nb_frames") or dur*fps); dur = frames/fps
    n = min(240, max(8, math.ceil(dur))); th = 96*int(b["height"])//int(b["width"])//2*2
    ff("-i", work/"base.mp4", "-an", "-vf", f"fps={n/dur:.6f}:start_time=0,scale=96:{th},tile={n}x1", "-frames:v", "1", "-q:v", "4", work/"strip.jpg")
    x = pcm(work/"base.mp4", 16000); k = len(x)//160
    e = [math.sqrt(sum(map(operator.mul, s, s))/160)/32768 for s in (x[i*160:i*160+160] for i in range(k))]
    top = sorted(e)[int(len(e)*.985)] or 1; wavef = [round(min(1, max(e[i:i+2])/top), 2) for i in range(0, len(e), 2)]
    info = dict(video=str(video), size=video.stat().st_size, mtime=video.stat().st_mtime, fps=fps, w=int(b["width"]), h=int(b["height"]), frames=frames, duration=round(dur, 3), thumbs=n, wave=wavef)
    lev = [20*math.log10(v+1e-6) for v in e]; lev = [(lev[max(0, i-1)]+2*lev[i]+lev[min(k-1, i+1)])/4 for i in range(k)]
    words, runs, why = listen(work, lev, dur, say); info["sound"] = runs; info["nowords"] = why
    write(work/"info.json", info); return info, words

def listen(work, e, dur, say):
    """The time of every word, and the stretches where there is sound at all."""
    o = sorted(e); thr = max(o[int(len(o)*.08)]+8, o[int(len(o)*.92)]-24); runs = []; i = 0
    while i < len(e):
        if e[i] > thr:
            j = i
            while j < len(e) and e[j] > thr: j += 1
            if j-i >= 7:
                if runs and i-runs[-1][1] < 9: runs[-1][1] = j
                else: runs.append([i, j])
            i = j
        else: i += 1
    sec = [[a/100, b/100] for a, b in runs]; cli = os.environ.get("WHISPER_CLI") or shutil.which("whisper-cli") or next((c for c in ("/opt/homebrew/bin/whisper-cli", "/usr/local/bin/whisper-cli", str(Path.home()/".local/bin/whisper-cli")) if Path(c).exists()), None)
    m = os.environ.get("WHISPER_MODEL"); dirs = [Path.home()/".cache/whisper.cpp", Path.home()/".local/share/whisper.cpp/models", Path.home()/"whisper.cpp/models"]
    m = Path(m) if m else next((d/f"ggml-{x}.bin" for x in ("small.en", "base.en", "small", "base", "medium.en") for d in dirs if (d/f"ggml-{x}.bin").exists()), None)
    if not cli or not m or not m.exists():
        say("NOTE: no speech tool found, so there are no words and no captions. Pauses still work. See the readme, \"Words\".")
        return [], sec, "whisper-cli is missing" if not cli else "the speech model is missing"
    say("Listening to every word ..."); ff("-i", work/"base.mp4", "-vn", "-ac", "1", "-ar", "16000", work/"voice16.wav"); name = re.search(r"ggml-(.+)\.bin", m.name)[1]
    run(cli, "-m", m, "-f", work/"voice16.wav", "-ojf", "-of", work/"heard", "-dtw", name.replace("-", "."), "-nfa", "-bs", "5", "-t", "4", *([] if name.endswith(".en") else ["-l", os.environ.get("WHISPER_LANG", "auto")])); W = []
    for s in json.loads((work/"heard.json").read_text(encoding="utf-8", errors="replace"))["transcription"]:
        for t in s["tokens"]:
            x = t["text"]
            if x.startswith("[_") or not x.strip(): continue
            if x[0] == " " or not W: W.append(dict(text=x.strip(), t=t["t_dtw"]/100, p=t["p"]))
            else: W[-1]["text"] += x; W[-1]["p"] = min(W[-1]["p"], t["p"]) if norm(x) else W[-1]["p"]
    W = [w for w in W if norm(w["text"]) and not re.match(r"^[\[(*]", w["text"])]; prev = -1.0
    for w in W: w["t"] = max(w["t"], prev+.03); prev = w["t"]
    prev = -1.0
    for n, w in enumerate(W):
        t = w["t"]; pt = W[n-1]["t"] if n else -1; ons = [a for a, b in sec if pt+.04 < a <= t+.12]
        if ons: st = ons[-1]
        else:
            lo, hi = max(pt+.05, t-.22), max(t+.01, pt+.06); ks = [k for k in range(int(lo*100), max(int(hi*100), int(lo*100)+1)+1) if 0 <= k < len(e)]
            st = min(ks, key=lambda k: e[k]+60*abs(k/100-(t-.06)))/100 if ks else t
        w["start"] = round(max(st, prev+.02, 0), 2); prev = w["start"]
    out = []
    for n, w in enumerate(W):
        nx = W[n+1]["start"] if n+1 < len(W) else dur; r = [q for q in sec if q[0] < nx and q[1] > w["start"]+.03]; end = min(nx, r[0][1] if r else w["start"]+.25)
        for q in r[1:]:
            if q[0]-end < .16 and q[0] < nx-.08: end = min(nx, q[1])
        out.append(dict(text=w["text"], start=w["start"], end=round(max(end, w["start"]+.04), 2), sure=round(w["p"], 2)))
    return out, sec, ""

# ---------- layers: a second picture or video, as half of the screen, small on top, or over everything ----------
HALF = {"top": "bottom", "bottom": "top", "left": "right", "right": "left"}   # where the layer is: where the person goes
PLACES = (*HALF, "corner", "full")
def window(place, W, H):
    a, b = H//4*2, W//4*2
    return {"top": (0, 0, W, a), "bottom": (0, a, W, H-a), "left": (0, 0, b, H), "right": (b, 0, W-b, H), "full": (0, 0, W, H)}[place]
def even(x): return math.floor(x/2+.5)*2
def box(l, W, H):
    """Left, top, width and height of a layer in the picture. editor.js has the same sums."""
    if l["place"] != "corner": return window(l["place"], W, H)
    w = even(l["width"]*W); return even(l["x"]*W), even(l["y"]*H), w, w if l["round"] else even(w*l["h"]/l["w"])

# ---------- marks: a card with steps, or a frame, an area or a line that points at something. The page draws them ----------
SHAPES, COLORS = ("frame", "area", "line"), ("green", "red", "yellow")
def tall(m, W, H):
    """How high a mark is, as a part of the picture. editor.js has the same sum."""
    if m["shape"] != "steps": return 0 if m["shape"] == "line" else m["height"]
    n = len(m["items"]); return m["width"]*(.1+(.15 if m["title"] else 0)+n*.165+(n-1)*.03)*W/H

# ---------- the edit ----------
def merged(cuts, dur):
    R = []
    for c in sorted(([max(0, c["a"]), min(dur, c["b"])] for c in cuts), key=lambda c: c[0]):
        if R and c[0] <= R[-1][1]+.02: R[-1][1] = max(R[-1][1], c[1])
        elif c[1] > c[0]: R.append(c)
    return R
def kept(cuts, dur):
    K, p = [], 0
    for a, b in merged(cuts, dur)+[[dur, dur]]:
        if a-p > .03: K.append([p, a])
        p = b
    return K

class Edit:
    """Every change goes through here, whether it comes from the person or from Claude."""
    def __init__(self, video):
        self.video, self.work, self.lock = video, folder(video), threading.RLock(); self.log, self.back, self.fwd = [], [], []; self.seen = 0; self.busy = None; self.frames = {}
        self.info = json.loads((self.work/"info.json").read_text(encoding="utf-8")); self.s = json.loads((self.work/"project.json").read_text(encoding="utf-8")); self.session = secrets.token_hex(4); self.s.setdefault("layers", []); self.s.setdefault("marks", [])
    def new(self): self.s["next"] += 1; return self.s["next"]
    def mark(self, by, do, at=None, **k): self.log.append(dict(n=len(self.log)+1, by=by, do=do, at=at, state=self.light(), **k))
    def light(self): return json.loads(json.dumps({k: v for k, v in self.s.items() if k != "words"}))
    def span(self, o):
        W, d = self.s["words"], self.info["duration"]
        if "words" in o:
            i, j = o["words"][0], o["words"][-1]
            if not (0 <= i <= j < len(W)): raise Oops(f"word numbers go from 0 to {len(W)-1}")
            return W[i]["start"], W[j]["end"]
        if "a" not in o or "b" not in o: raise Oops('say where: "words": [from, to] or "a" and "b" in seconds of the original')
        a, b = float(o["a"]), float(o["b"])
        if not (math.isfinite(a) and math.isfinite(b) and -.01 <= a < b <= d+.05): raise Oops(f"times go from 0 to {d}")
        return max(0, a), min(d, b)
    def later(self, a, sec):
        """The moment in the original that comes this many seconds later in the finished video."""
        t = a
        for x, y in kept(self.s["cuts"], self.info["duration"]):
            if y <= a: continue
            x = max(x, a)
            if y-x >= sec: return x+sec
            sec -= y-x; t = y
        return t
    def media(self, p, n):
        """Gets a picture or a video ready to lie on top. The file itself is only read."""
        p = p if p.is_absolute() else self.video.parent/p
        if not p.is_file(): raise Oops(f"file not found: {p}")
        try: j = json.loads(run(tool("ffprobe"), "-v", "error", "-show_streams", "-show_format", "-of", "json", p).stdout)
        except Oops: raise Oops(f"{p.name} is not a picture or video I can read")
        v = next((x for x in j["streams"] if x["codec_type"] == "video" and not x.get("disposition", {}).get("attached_pic")), None); kind = j["format"].get("format_name", "")
        if not v: raise Oops(f"there is no picture in {p.name}")
        if kind == "image2" or kind.endswith("_pipe") or float(j["format"].get("duration") or 0) < .1:
            px = v.get("pix_fmt", ""); alpha = px == "pal8" or px.startswith(("yuva", "rgba", "bgra", "argb", "abgr", "ya", "gbrap")); f = f"L{n}."+("png" if alpha else "jpg")
            ff("-i", p, "-frames:v", "1", "-update", "1", "-vf", "scale='if(gt(iw,ih),min(iw,2400),-2)':'if(gt(iw,ih),-2,min(ih,2400))',"+("format=rgba" if alpha else "format=yuvj444p"), *([] if alpha else ["-q:v", "2"]), self.work/f); extra = dict(kind="picture", clear=bool(alpha))
        else:
            f = f"L{n}.mp4"; snd = any(x["codec_type"] == "audio" for x in j["streams"]); fps = self.info["fps"]
            ff("-i", p, "-map", "0:v:0", *(["-map", "0:a:0", "-af", "aresample=48000:async=1:first_pts=0", "-ac", "2", "-c:a", "aac", "-b:a", "192k"] if snd else []), "-t", "900", "-vf", steady(v, fps, lambda m: None), "-c:v", "libx264", "-crf", "16", "-preset", "veryfast", "-g", str(max(2, fps//2)), "-movflags", "+faststart", self.work/f)
            extra = dict(kind="video", clear=False, sound=snd, gain=round(max(-20, min(20, self.lufs(self.work/"base.mp4")-self.lufs(self.work/f))), 1) if snd else 0)
        q = json.loads(run(tool("ffprobe"), "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,duration", "-of", "json", self.work/f).stdout)["streams"][0]
        return dict(file=f, w=int(q["width"]), h=int(q["height"]), len=round(float(q.get("duration") or 0), 2) if extra["kind"] == "video" else 0, **extra)
    def settle(self, l):
        """A small layer always stays inside the picture."""
        W, H = self.info["w"], self.info["h"]; k = W/H*(1 if l["round"] else l["h"]/l["w"]); l["width"] = round(min(l["width"], .98/k), 4); l["x"] = round(max(0, min(1-l["width"], l["x"])), 4); l["y"] = round(max(0, min(1-l["width"]*k, l["y"])), 4)
    def pauses(self, over=.35):
        """Quiet stretches between two words. A sound nobody recognized is never cut away silently."""
        d, W, S = self.info["duration"], self.s["words"], self.info["sound"]; edges = [[w["start"], w["end"]] for w in W]+[s for s in S if s[1]-s[0] >= .12]; out, p = [], None
        for a, b in sorted(edges)+[[d, d]]:
            lo = 0 if p is None else p+.09; hi = d if a >= d else a-.07
            if hi-lo > .03 and (a-(p or 0)) > over: out.append([round(lo, 2), round(hi, 2)])
            p = max(p or 0, b)
        return out
    def repeats(self):
        """The same start said twice: the first try goes, the last one stays."""
        W = [norm(w["text"]) for w in self.s["words"]]; out = []; i = 0
        while i < len(W)-4:
            best = None
            for j in range(i+2, min(i+45, len(W)-2)):
                n = 0
                while j+n < len(W) and i+n < j and W[i+n] == W[j+n]: n += 1
                if n >= 4: best = j
            if best:
                a = i-1 if i and W[i-1] in ("so", "and", "but", "okay", "ok", "well") and not (out and out[-1][1] >= i-1) else i
                out.append([a, best-1]); i = best
            else: i += 1
        return out
    def cut(self, a, b, why, by):
        a, b = round(a, 3), round(b, 3)
        if any(a >= x-.011 and b <= y+.011 for x, y in merged(self.s["cuts"], self.info["duration"])): return False
        if self.info["duration"]-sum(y-x for x, y in merged(self.s["cuts"]+[dict(a=a, b=b)], self.info["duration"])) < .3: raise Oops("that would leave nothing of the video")
        self.s["cuts"].append(dict(id=self.new(), a=a, b=b, why=why)); self.mark(by, "cut", dict(a=a, b=b)); return True
    def do(self, o, by="You"):
        """One change. If anything about it is wrong, the edit stays as it was."""
        if not isinstance(o, dict): raise Oops("a change looks like {\"op\": ...}")
        with self.lock:
            old, n = json.dumps(self.s), len(self.log)
            try: return self.change(o, by)
            except Exception: self.s = json.loads(old); del self.log[n:]; raise
    def change(self, o, by):
        by = re.sub(r"[^\w ]", "", str(o.get("by") or by))[:14] or "Claude"; op = o.get("op"); s, W, d = self.s, self.s["words"], self.info["duration"]; before = json.dumps(s); n0 = len(self.log); said = ""
        def num(k, lo, hi, old):
            x = float(o.get(k, old))
            if not math.isfinite(x): raise Oops(f"{k} must be a number")
            return x if k not in o else max(lo, min(hi, x))
        if op in ("undo", "redo"):
            x, y = (self.back, self.fwd) if op == "undo" else (self.fwd, self.back)
            if not x: return "nothing to "+op
            y.append(before); self.s = json.loads(x.pop()); self.mark(by, op); self.save(); return op+" done"
        if op == "cut":
            a, b = self.span(o)
            if "words" in o:                    # take the quiet around the words along, but never a neighbour
                i, j = o["words"][0], o["words"][-1]; a = max(W[i-1]["end"]+.09 if i else 0, a-.07) if i else 0; b = min(W[j+1]["start"]-.07, d) if j+1 < len(W) else d; b = max(b, W[j]["end"])
            self.cut(a, b, "words" if "words" in o else "cut", by)
        elif op == "keep":
            a, b = self.span(o); hit = [c for c in s["cuts"] if c["a"] < b-.005 and c["b"] > a+.005]; s["cuts"] = [c for c in s["cuts"] if c not in hit]
            for c in hit:
                if "exact" in o or "words" in o:
                    for x, y in ((c["a"], a-.02), (b+.02, c["b"])):
                        if y-x > .12: s["cuts"].append(dict(c, id=self.new(), a=round(x, 3), b=round(y, 3)))
            self.mark(by, "keep", dict(a=a, b=b))
        elif op == "trim":
            c = next((c for c in s["cuts"] if c["id"] == o.get("id")), None)
            if not c: raise Oops("no cut with this id")
            a, b = num("a", 0, d, c["a"]), num("b", 0, d, c["b"])
            if b-a < .02: s["cuts"].remove(c)
            else: c["a"], c["b"] = round(a, 3), round(b, 3)
            self.mark(by, "trim", dict(a=a, b=max(a, b)))
        elif op == "cut_pauses":
            P = self.pauses(num("over", .15, 5, .35)); n = sum(self.cut(a, b, "pause", by) for a, b in P); said = f"{n} pauses cut"
        elif op == "cut_repeats":
            n = 0
            for i, j in self.repeats(): n += self.cut(W[i-1]["end"]+.09 if i else 0, W[j+1]["start"]-.07, "repeat", by)
            said = f"{n} false starts cut"
        elif op == "word":
            i = int(o["i"]); t = str(o["text"]).strip()[:80]
            if not (0 <= i < len(W)) or not t: raise Oops("which word, and what should it say?")
            W[i]["text"] = t; W[i]["sure"] = 1; self.mark(by, "word", dict(word=i), text=t)
        elif op == "captions":
            c = s["captions"]
            if "on" in o: c["on"] = bool(o["on"])
            if "style" in o:
                if o["style"] not in ("clean", "yellow", "box", "serif"): raise Oops("styles are clean, yellow, box, serif")
                c["style"] = o["style"]; c["on"] = True
            c["size"] = num("size", .5, 1.8, c["size"]); c["y"] = num("y", .08, .94, c["y"]); c["words"] = int(num("words", 1, 6, c["words"])); self.mark(by, "captions", dict(ui="style" if "style" in o or "on" in o else "size" if "size" in o else "y"))
        elif op in ("zoom", "title"):
            a, b = self.span(o); L = s[op+"s"]; x = dict(id=self.new(), a=round(a, 3), b=round(b, 3))
            if op == "zoom": x["amount"] = num("amount", .03, .8, .15); L[:] = [z for z in L if z["b"] <= a+.01 or z["a"] >= b-.01]
            else:
                x["text"] = str(o.get("text", "")).strip()[:90]; x["y"] = num("y", .04, .9, .11)
                if not x["text"]: raise Oops("what should the title say?")
                x["look"] = self.kind(o, "look", ("box", "plain"), "box")
            L.append(x); L.sort(key=lambda z: z["a"]); self.mark(by, op, dict(a=a, b=b), id=x["id"])
        elif op in ("steps", "mark"):
            a, b = self.span(o); x = dict(id=self.new(), a=round(a, 3), b=round(b, 3), shape="steps", x=.2, y=.575, width=.6, title="", items=[], now=0) if op == "steps" else dict(id=self.new(), a=round(a, 3), b=round(b, 3), shape="frame", color="green", x=.3, y=.6, width=.4, height=.12)
            if len(s["marks"]) > 39: raise Oops("40 marks are the most")
            self.point(x, o, num); s["marks"].append(x); s["marks"].sort(key=lambda z: z["a"]); self.mark(by, op, dict(a=a, b=b), id=x["id"]); said = f"{op} {x['id']}"
        elif op == "template":
            old = self.back                         # one step for undo, not ten
            try: said = self.template(o, by)
            finally: self.back = old
        elif op == "layer":
            pl = o.get("place", "bottom" if self.info["h"] >= self.info["w"] else "right")
            if pl not in PLACES: raise Oops("place is where the picture goes: "+", ".join(PLACES))
            if not o.get("path"): raise Oops('which file? "path": "photo.jpg"')
            if len(s["layers"]) > 23: raise Oops("24 layers are the most")
            if o.get("all"): a, b = 0, d
            elif "words" in o or "b" in o: a, b = self.span(o)
            else: a, b = self.span(dict(a=o.get("a", 0), b=d))[0], None
            n = self.new(); wide = self.info["w"] > self.info["h"]; x = dict(id=n, a=round(a, 3), b=0, name=str(o.get("name") or Path(str(o["path"])).stem)[:60], place=pl, x=.69 if wide else .57, y=.06, width=.28 if wide else .38, round=False, whole=False, pos=.5, you=.3 if pl in ("top", "bottom") else .5, loud=0, start=0)
            x.update(self.media(Path(str(o["path"])).expanduser(), n)); x["b"] = round(self.later(a, x["len"] or 4) if b is None else b, 3)
            if x["b"]-x["a"] < .05: raise Oops("there is no room left here")
            s["layers"].append(x); self.shape(x, o, num); self.mark(by, "layer", dict(a=x["a"], b=x["b"]), id=n); said = f"layer {n}"
        elif op == "change":
            x = next((x for k in ("zooms", "titles", "layers", "marks") for x in s[k] if x["id"] == o.get("id")), None)
            if not x: raise Oops("no zoom, title, layer or mark with this id")
            if "a" in o or "b" in o: x["a"], x["b"] = (round(v, 3) for v in self.span(dict(a=o.get("a", x["a"]), b=o.get("b", x["b"]))))
            if "place" in x: self.shape(x, o, num)
            elif "shape" in x: self.point(x, o, num)
            elif "amount" in x: x["amount"] = num("amount", .03, .8, x["amount"])
            else: x["y"] = num("y", .04, .9, x["y"]); x["text"] = str(o.get("text", x["text"])).strip()[:90] or x["text"]; x["look"] = self.kind(o, "look", ("box", "plain"), x.get("look", "box"))
            self.mark(by, "change", dict(a=x["a"], b=x["b"]), id=x["id"])
        elif op == "remove":
            n = sum(len(s[k]) for k in ("zooms", "titles", "layers", "marks", "cuts"))
            for k in ("zooms", "titles", "layers", "marks", "cuts"): s[k] = [x for x in s[k] if x["id"] != o.get("id")]
            if n == sum(len(s[k]) for k in ("zooms", "titles", "layers", "marks", "cuts")): raise Oops("nothing has this id")
            self.mark(by, "remove")
        elif op == "look":
            for k in ("light", "color"): s["look"][k] = num(k, -1, 1, s["look"][k])
            self.mark(by, "look", dict(ui="light" if "light" in o else "color"))
        elif op == "levels":
            for k in ("voice", "music"): s["levels"][k] = num(k, 0, 1, s["levels"][k])
            self.mark(by, "levels", dict(ui="voice" if "voice" in o else "music"))
        elif op == "music":
            if o.get("path") is None: s["music"] = None
            else: s["music"] = self.music(Path(str(o["path"])).expanduser())
            self.mark(by, "music", dict(ui="music"))
        elif op == "note":
            t = str(o.get("text", "")).strip()[:160]
            if not t: raise Oops("the note is empty")
            x = dict(id=self.new(), by=by, text=t, done=False); s["notes"] = (s["notes"]+[x])[-6:]; self.mark(by, "note", dict(ui="notes")); said = f"note {x['id']}"
        elif op == "note_done":
            x = next((x for x in s["notes"] if x["id"] == o.get("id")), None)
            if not x: raise Oops("no note with this id")
            x["done"] = True; self.mark(by, "note_done", dict(ui="notes"))
        elif op == "export":
            if by != "You" and time.time()-self.seen > 4: raise Oops("the editor must be open in the browser to save the video, because the browser draws the captions")
            self.mark(by, "export", dict(ui="export")); return "saving, look at state for the result"
        else: raise Oops(f"unknown op {op!r}")
        if json.dumps(self.s) != before: self.back = (self.back+[before])[-200:]; self.fwd = []; self.save()
        return said or ("done" if len(self.log) > n0 else "nothing to change")
    def kind(self, o, k, good, old):
        if k in o and o[k] not in good: raise Oops(f"{k} is one of: "+", ".join(good))
        return o.get(k, old)
    def point(self, x, o, num):
        """A card with steps, or something that points."""
        W, H = self.info["w"], self.info["h"]
        if x["shape"] == "steps":
            if "title" in o: x["title"] = str(o["title"]).strip()[:40]
            if "items" in o: x["items"] = [str(t).strip()[:32] for t in o["items"] if str(t).strip()][:7] if isinstance(o["items"], list) else []
            if not x["items"]: raise Oops('which steps? "items": ["First", "Second"]')
            x["now"] = int(num("now", 0, len(x["items"]), min(x["now"], len(x["items"]))))
        else: x["shape"] = self.kind(o, "shape", SHAPES, x["shape"]); x["color"] = self.kind(o, "color", COLORS, x["color"]); x["height"] = round(num("height", .01, 1, x["height"]), 4)
        x["width"] = round(num("width", .05, 1, x["width"]), 4); k = tall(x, W, H)
        if x["shape"] == "steps" and k > .9: x["width"] = round(x["width"]*.9/k, 4); k = .9
        x["x"] = round(max(0, min(1-x["width"], num("x", 0, 1, x["x"]))), 4); x["y"] = round(max(0, min(1-k, num("y", 0, 1, x["y"]))), 4)
    def template(self, o, by):
        """Show and explain: one word at a time under the chin, the example on the chest, a big line for every part."""
        self.kind(o, "name", ("explain",), "explain"); s, W, d = self.s, self.s["words"], self.info["duration"]; parts = o.get("parts") or []; tall_ = self.info["h"] >= self.info["w"]
        if not isinstance(parts, list) or not all(isinstance(p, dict) and str(p.get("text", "")).strip() and isinstance(p.get("word"), int) and 0 <= p["word"] < len(W) for p in parts): raise Oops('parts look like [{"word": 12, "text": "Say who it is for"}]')
        parts = sorted(parts, key=lambda p: p["word"]); end = W[int(o["until"])]["end"] if str(o.get("until", "")).isdigit() and int(o["until"]) < len(W) else d; at = [W[p["word"]]["start"] for p in parts]
        if any(b-a < .3 for a, b in zip(at, at[1:]+[end])): raise Oops("two parts are on top of each other")
        s["captions"].update(on=True, style="clean", words=1, size=.8, y=.53 if tall_ else .9); self.mark(by, "captions", dict(ui="y"))
        names = [str(p["text"]).strip()[:32] for p in parts]
        if parts and at[0] > 1: self.change(dict(op="steps", a=max(0, at[0]-6), b=at[0], title=str(o.get("title", "")), items=names, **({} if tall_ else dict(x=.04, y=.12, width=.3))), by)
        for i, (a, b) in enumerate(zip(at, at[1:]+[end])): self.change(dict(op="title", a=a, b=b, text=f"{i+1}. {names[i]}", y=.1 if tall_ else .05, look="plain"), by)
        if o.get("path"):
            self.change(dict(op="layer", path=o["path"], a=at[0] if at else float(o.get("a", 0)), b=end, place="corner", name=o.get("file", Path(str(o["path"])).stem)), by); self.chest(s["layers"][-1]); self.mark(by, "change", dict(a=s["layers"][-1]["a"], b=s["layers"][-1]["b"]), id=s["layers"][-1]["id"])
        return "the template is in"
    def chest(self, l):
        """In the middle, below the face: like something the person holds up."""
        W, H = self.info["w"], self.info["h"]; l["place"] = "corner"; l["round"] = False
        l["width"] = min(.86, .385*H/W*l["w"]/l["h"]) if H >= W else min(.4, .7*H/W*l["w"]/l["h"]); l["x"] = .5-l["width"]/2 if H >= W else .97-l["width"]; l["y"] = .575 if H >= W else .14; self.settle(l)
    def shape(self, x, o, num):
        if o.get("chest"): self.chest(x)
        if "place" in o:
            if o["place"] not in PLACES: raise Oops("place is where the picture goes: "+", ".join(PLACES))
            if (o["place"] in ("top", "bottom")) != (x["place"] in ("top", "bottom")): x["you"] = .3 if o["place"] in ("top", "bottom") else .5
            x["place"] = o["place"]
        for k in ("round", "whole"):
            if k in o: x[k] = bool(o[k])
        for k, lo in (("x", 0), ("y", 0), ("width", .08), ("pos", 0), ("you", 0), ("loud", 0)): x[k] = num(k, lo, 1, x[k])
        x["start"] = round(num("start", 0, max(0, x["len"]-.2), x["start"]), 2); self.settle(x)
        if o.get("front"): L = self.s["layers"]; L.remove(x); L.append(x)
    def save(self): write(self.work/"project.json", self.s)
    def music(self, p):
        p = p if p.is_absolute() else self.video.parent/p
        if not p.is_file(): raise Oops(f"music not found: {p}")
        ff("-i", p, "-vn", "-ac", "2", "-ar", "48000", "-t", "1200", "-c:a", "aac", "-b:a", "192k", self.work/"music.m4a"); return dict(name=p.stem[:60], gain=round(self.lufs(self.work/"base.mp4")-self.lufs(self.work/"music.m4a"), 1), v=self.new())
    def lufs(self, p, peak=False):
        e = run(tool("ffmpeg"), "-nostdin", "-hide_banner", "-nostats", "-i", p, "-vn", "-af", "ebur128=peak=true", "-f", "null", "-").stderr.decode(errors="replace"); e = e[e.rindex("Summary"):]; i = float(re.search(r"I:\s+(-?[\d.]+)", e)[1]); q = re.search(r"Peak:\s+(-?[\d.]+)", e)
        return (i, float(q[1]) if q else -99) if peak else i

    # ---------- saving the video ----------
    def export(self, plan):
        """plan: [[seconds, picture number], ...] drawn by the page. Everything else comes from the edit."""
        s, f = self.s, self.info["fps"]; w, h, n = self.info["w"], self.info["h"], self.info["frames"]; t = self.work/"out"; K = [[round(a*f), min(n, round(b*f))] for a, b in kept(s["cuts"], self.info["duration"])]; K = [k for k in K if k[1] > k[0]]; total = sum(b-a for a, b in K)
        self.busy = dict(pct=1, state="sound"); x = pcm(self.work/"base.mp4", 48000, 2); out = array.array("h"); fade = 384
        for a, b in K:
            y = x[round(a*48000/f)*2:round(b*48000/f)*2]; y.extend([0]*(2*(round(b*48000/f)-round(a*48000/f))-len(y))); m = len(y)//2
            for i in range(min(fade, m//2)):
                for c in (0, 1): y[i*2+c] = int(y[i*2+c]*i/fade); y[-1-i*2-c] = int(y[-1-i*2-c]*i/fade)
            out.extend(y)
        if sys.byteorder == "big": out.byteswap()
        with wave.open(str(t/"voice.wav"), "wb") as q: q.setnchannels(2); q.setsampwidth(2); q.setframerate(48000); q.writeframes(out.tobytes())
        dur = total/f; lv = s["levels"]; mus = s["music"] and (self.work/"music.m4a").exists() and lv["music"] > 0
        mix = f"[0:a]volume={lv['voice']:.3f}[v]"; inp = ["-i", "voice.wav"]
        if mus: inp += ["-stream_loop", "-1", "-i", "../music.m4a"]; mix += f";[1:a]volume={s['music']['gain']:.1f}dB,volume={lv['music']**2:.4f},atrim=0:{dur:.3f},afade=t=in:d=0.2,afade=t=out:st={max(0, dur-.9):.3f}:d=0.9[m];[v][m]amix=inputs=2:duration=first:normalize=0[o]"
        else: mix += ";[v]anull[o]"
        new = lambda r: sum(max(0, min(r*f, b)-a) for a, b in K); ends = [0]
        for a, b in K: ends.append(ends[-1]+b-a)
        near = lambda x, way: next((e for e in ends if 0 < (x-e)*way < .15*f), x)      # a layer never starts or ends a blink beside a cut
        lay = [(l, round(near(new(l["a"]), 1)), round(near(new(l["b"]), -1))) for l in sorted(s["layers"], key=lambda l: l["place"] == "corner")]; lay = [q for q in lay if q[2] > q[1] and (self.work/q[0]["file"]).exists()]; loud = [q for q in lay if q[0].get("sound") and q[0]["loud"] > 0]
        if loud:                                # the sound of a layer joins the voice
            mix = mix[:-3]+"[o0]"; k = inp.count("-i")
            for i, (l, a, b) in enumerate(loud): inp += ["-ss", f"{l['start']:.3f}", "-t", f"{(b-a)/f:.3f}", "-i", "../"+l["file"]]; mix += f";[{k+i}:a]aformat=sample_rates=48000:channel_layouts=stereo,volume={l['gain']:.1f}dB,volume={l['loud']:.3f},afade=t=in:d=0.02,adelay={round(a*1000/f)}:all=1[x{i}]"
            mix += ";[o0]"+"".join(f"[x{i}]" for i in range(len(loud)))+f"amix=inputs={len(loud)+1}:duration=first:normalize=0[o]"
        ff(*inp, "-filter_complex", mix, "-map", "[o]", "-c:a", "pcm_f32le", "-t", f"{dur:.3f}", "mix.wav", cwd=t); g = -14-self.lufs(t/"mix.wav") if lv["voice"] or mus or loud else 0
        lines = []
        for i, (at, pic) in enumerate(plan): lines += [f"file 'c{int(pic)}.png'", f"duration {max(.001, (plan[i+1][0] if i+1 < len(plan) else dur+.2)-at):.5f}"]
        (t/"list.txt").write_text("ffconcat version 1.0\n"+"\n".join(lines+[f"file 'c{int(plan[-1][1])}.png'"])+"\n")
        c, l = 1+.9*s["look"]["color"]*(1 if s["look"]["color"] < 0 else .5), 1/(1+.35*s["look"]["light"]); V = ["select='"+"+".join(f"between(n\\,{a}\\,{b-1})" for a, b in K)+"'", f"setpts=N/{f}/TB"]
        if abs(l-1) > .004: V.append("format=gbrp,lutrgb="+":".join(f"{x}='255*pow(val/255\\,{l:.4f})'" for x in "rgb")+",format=yuv420p")
        if abs(c-1) > .004: V.append(f"lutyuv=u='clip(128+(val-128)*{c:.4f}\\,16\\,240)':v='clip(128+(val-128)*{c:.4f}\\,16\\,240)'")
        Z = []
        for z in s["zooms"]:
            a, b = new(z["a"]), new(z["b"]); r = .18*f
            if b-a > 2: Z.append(f"{z['amount']:.3f}*clip((on-{a:.1f})/{r:.1f}\\,0\\,1)*(2-clip((on-{a:.1f})/{r:.1f}\\,0\\,1))*clip(({b:.1f}-on)/{r:.1f}\\,0\\,1)")
        if Z: V.append(f"zoompan=z='1+{'+'.join(Z)}':x='(iw-iw/zoom)*0.5':y='(ih-ih/zoom)*{FACE}':d=1:s={w}x{h}:fps={f}")
        G, more, k = ["[0:v]"+",".join(V)+"[a]"], [], 3; cur = "a"; when = {}; half = [i for i, q in enumerate(lay) if q[0]["place"] in HALF]
        for i, (l, a, b) in enumerate(lay): when[i] = f"between(n,{a},{b-1})"+"".join(f"*not(between(n,{lay[j][1]},{lay[j][2]-1}))" for j in half if i in half and j > i)   # one split at a time, the front one wins
        if half: G.append(f"[a]split={len(half)+1}[a0]"+"".join(f"[n{i}]" for i in half)); cur = "a0"
        for i in half:                          # the person moves into the other half
            l = lay[i][0]; x2, y2, w2, h2 = window(HALF[l["place"]], w, h); G.append(f"[n{i}]crop={w2}:{h2}:{int((w-w2)*l['you']/2)*2}:{int((h-h2)*l['you']/2)*2}[p{i}];[{cur}][p{i}]overlay={x2}:{y2}:enable='{when[i]}':format=yuv420[u{i}]"); cur = f"u{i}"
        for i, (l, a, b) in enumerate(lay):
            X, Y, bw, bh = box(l, w, h); on = f"enable='{when[i]}'"
            z = (min if l["whole"] and l["place"] != "corner" else max)(bw/l["w"], bh/l["h"]); up = math.ceil if z*l["w"] >= bw-1 and z*l["h"] >= bh-1 else math.floor; sw, sh = max(2, up(round(z*l["w"]/2, 3))*2), max(2, up(round(z*l["h"]/2, 3))*2)
            src = "../"+l["file"]
            if l["clear"] and l["place"] in HALF: src = f"f{i}.png"; ff("-i", self.work/l["file"], "-vf", "split[a][b];[a]drawbox=c=0x101114:t=fill:replace=1[c];[c][b]overlay=format=rgb,format=rgb24", "-frames:v", "1", "-update", "1", t/src)
            more += (["-ss", f"{l['start']:.3f}", "-t", f"{(b-a)/f+.1:.3f}"] if l["kind"] == "video" else [])+["-i", src]; q = f"[{k}:v]"+(f"fps={f}," if l["kind"] == "video" else "")+f"scale={sw}:{sh}:flags=lanczos:out_color_matrix=bt709:out_range=tv,format=yuva420p"; k += 1
            if sw >= bw and sh >= bh: q += f",crop={bw}:{bh}:{int((sw-bw)*l['pos']/2)*2}:{int((sh-bh)*l['pos']/2)*2}"
            else: q += f",pad={bw}:{bh}:{(bw-sw)//4*2}:{(bh-sh)//4*2}:color={'black@0' if l['clear'] and l['place'] == 'full' else '0x101114'}"
            q += ",setsar=1"
            if l["place"] == "corner" and (l["round"] or not l["clear"]):
                r = bw/2 if l["round"] else .04*min(w, h); d = f"hypot(max(abs(X+.5-W/2)-(W/2-{r:.2f})\\,0)\\,max(abs(Y+.5-H/2)-(H/2-{r:.2f})\\,0))-{r:.2f}"
                ff("-f", "lavfi", "-i", f"color=black:s={bw}x{bh},format=gray,geq=lum='255*clip(.5-({d})\\,0\\,1)'", "-frames:v", "1", "-update", "1", t/f"m{i}.png"); more += ["-i", f"m{i}.png"]; q += f"[r{i}];[{k}:v]format=gray[g{i}];[r{i}][g{i}]alphamerge"; k += 1
            G.append(q+f",setpts=PTS-STARTPTS+{a/f:.5f}/TB[l{i}];[{cur}][l{i}]overlay={X}:{Y}:eof_action=repeat:{on}:format=yuv420[v{i}]"); cur = f"v{i}"
        (t/"graph.txt").write_text(";".join(G)+f";[1:v]format=rgba,fps={f},scale=out_color_matrix=bt709:out_range=tv,format=yuva420p[c];[{cur}][c]overlay=0:0:eof_action=repeat:format=yuv420,format=yuv420p[o]")
        ver = re.search(r"version n?(\d+)", run(tool("ffmpeg"), "-version").stdout.decode()); flag = "-/filter_complex" if not ver or int(ver[1]) >= 7 else "-filter_complex_script"
        p = subprocess.Popen([tool("ffmpeg"), "-nostdin", "-v", "error", "-y", "-progress", "pipe:1", "-i", "../base.mp4", "-f", "concat", "-safe", "0", "-i", "list.txt", "-i", "mix.wav", *more, flag, "graph.txt", "-map", "[o]", "-map", "2:a", "-af", f"aresample=192000,volume={g:.2f}dB,alimiter=limit=0.82:attack=4:release=60:level=false,aresample=48000", "-frames:v", str(total), "-c:v", "libx264", "-crf", "17", "-preset", "fast", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-c:a", "aac", "-b:a", "256k", "-t", f"{dur:.3f}", "-movflags", "+faststart", "new.mp4"], cwd=t, stdout=subprocess.PIPE, stderr=open(t/"error.txt", "wb"), **NOWIN)
        for line in p.stdout:
            q = re.match(rb"frame=(\d+)", line)
            if q: self.busy = dict(pct=min(99, 5+94*int(q[1])//max(1, total)), state="picture")
        if p.wait(): raise Oops("saving failed: "+(t/"error.txt").read_text(errors="replace")[-500:])
        dst = self.video.with_name(self.video.stem+"-edited.mp4"); k = 2
        while dst.exists(): dst = self.video.with_name(f"{self.video.stem}-edited-{k}.mp4"); k += 1
        shutil.move(str(t/"new.mp4"), str(dst)); _, d2 = probe(dst); i, pk = self.lufs(dst, True); self.last = dst
        self.busy = dict(pct=100, state="done", file=dst.name, seconds=round(d2, 2), loudness=i, peak=pk, w=w, h=h)

    def text(self):
        s, W, d = self.s, self.s["words"], self.info["duration"]; R = merged(s["cuts"], d); o = [f"{self.video.name}: {d:.1f} s, now {sum(b-a for a, b in kept(s['cuts'], d)):.1f} s. {self.info['w']}x{self.info['h']}, {self.info['fps']} fps"]
        if self.info["nowords"]: o.append("No words: "+self.info["nowords"])
        o.append("\nword numbers (~ is cut, ? is not sure):"); line = ""
        for i, w in enumerate(W):
            gone = any(a <= (w["start"]+w["end"])/2 <= b for a, b in R); x = f"{i}:{'~' if gone else ''}{w['text']}{'?' if w['sure'] < .5 else ''} "
            if i and w["start"]-W[i-1]["end"] > .35: line += f"[pause {w['start']-W[i-1]['end']:.1f}s] "
            line += x
            if len(line) > 110: o.append(line); line = ""
        o += [line, "\nfalse starts found: "+(", ".join(f"words {a} to {b}" for a, b in self.repeats()) or "none")]
        lone = [q for q in self.info["sound"] if q[1]-q[0] >= .12 and not any(w["start"] < q[1] and w["end"] > q[0] for w in W)]
        if lone: o.append("sound without a word (um, breath, noise?): "+", ".join(f"{a:.2f}-{b:.2f}" for a, b in lone))
        for k in ("captions", "zooms", "titles", "layers", "marks", "look", "levels", "music", "notes"): o.append(f"{k}: {json.dumps(s[k], ensure_ascii=False)}")
        o.append(f"last save: {json.dumps(self.busy)}" if self.busy else "not saved yet"); o.append("editor open in the browser: "+("yes" if time.time()-self.seen < 4 else "no")); return "\n".join(o)

# ---------- the server, only for this computer ----------
def serve(video):
    E = Edit(video); key = secrets.token_urlsafe(24)
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        def log_message(self, *a): pass
        def out(self, code, body=b"", kind="application/json", **h):
            body = body if isinstance(body, bytes) else (body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)).encode(); self.send_response(code); self.send_header("Content-Type", kind+("; charset=utf-8" if kind.startswith(("text", "application/json")) else "")); self.send_header("Content-Length", str(len(body)))
            for k, v in dict({"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY", "Content-Security-Policy": "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'"}, **{k.replace("_", "-"): v for k, v in h.items()}).items(): self.send_header(k, v)
            self.end_headers(); self.wfile.write(body)
        def allowed(self):
            host = self.headers.get("Host", ""); me = {f"127.0.0.1:{port}", f"localhost:{port}"}; org = self.headers.get("Origin")
            if host not in me or (org and urllib.parse.urlparse(org).netloc not in me): return False
            c = re.search(r"(?:^|;\s*)editor%d=([\w-]+)" % port, self.headers.get("Cookie", "")); given = c[1] if c else self.headers.get("X-Key", ""); return secrets.compare_digest(given, key)
        def file(self, p, kind=None):
            if not p.is_file(): return self.out(404, "not here", "text/plain")
            size = p.stat().st_size; a, b, code = 0, size-1, 200; r = re.match(r"bytes=(\d*)-(\d*)$", self.headers.get("Range", ""))
            if r and (r[1] or r[2]):
                a, b = (int(r[1]), min(size-1, int(r[2]) if r[2] else size-1)) if r[1] else (max(0, size-int(r[2])), size-1); code = 206
                if a > b: return self.out(416, "", "text/plain", Content_Range=f"bytes */{size}")
            self.send_response(code); self.send_header("Content-Type", kind or mimetypes.guess_type(p.name)[0] or "application/octet-stream"); self.send_header("Content-Length", str(b-a+1)); self.send_header("Accept-Ranges", "bytes"); self.send_header("Cache-Control", "no-store"); self.send_header("X-Content-Type-Options", "nosniff")
            if code == 206: self.send_header("Content-Range", f"bytes {a}-{b}/{size}")
            self.end_headers()
            with p.open("rb") as q:
                q.seek(a); left = b-a+1
                while left > 0:
                    x = q.read(min(left, 1 << 18))
                    if not x: break
                    self.wfile.write(x); left -= len(x)
        def do_GET(self):
            u = urllib.parse.urlparse(self.path); q = urllib.parse.parse_qs(u.query)
            try:
                if u.path == "/" and q.get("key") and secrets.compare_digest(q["key"][0], key) and self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}"): return self.out(303, "", "text/plain", Location="/", Set_Cookie=f"editor{port}={key}; HttpOnly; SameSite=Strict; Path=/")
                if not self.allowed(): return self.out(403, "Open the editor with the link Claude gave you.", "text/plain")
                if u.path == "/": return self.file(UI/"index.html", "text/html; charset=utf-8")
                if u.path in ("/editor.css", "/editor.js", "/icons.js", "/inter.woff2", "/logo.svg", "/logo-dark.svg"): return self.file(UI/u.path[1:], {"js": "text/javascript; charset=utf-8", "css": "text/css; charset=utf-8", "woff2": "font/woff2", "svg": "image/svg+xml"}[u.path.rsplit(".", 1)[1]])
                if u.path in ("/base.mp4", "/strip.jpg", "/music.m4a"): return self.file(E.work/u.path[1:])
                if re.fullmatch(r"/L\d+\.(mp4|png|jpg)", u.path): return self.file(E.work/u.path[1:])
                if u.path == "/saved.mp4" and getattr(E, "last", None): return self.file(E.last)
                if u.path == "/api/all": return self.out(200, dict(session=E.session, info={k: v for k, v in E.info.items() if k != "video"}, name=E.video.stem, state=E.s, n=len(E.log), pauses=E.pauses()))
                if u.path == "/api/new": E.seen = time.time(); n = int(q.get("since", ["0"])[0]); return self.out(200, dict(session=E.session, log=E.log[n:], n=len(E.log), busy=E.busy, undo=len(E.back), redo=len(E.fwd)))
                if u.path == "/api/state": return self.out(200, E.text(), "text/plain")
                self.out(404, "not here", "text/plain")
            except (BrokenPipeError, ConnectionResetError): pass
            except Exception as x: self.out(500, dict(error=str(x)))
        def do_POST(self):
            u = urllib.parse.urlparse(self.path); q = urllib.parse.parse_qs(u.query); size = int(self.headers.get("Content-Length") or 0)
            if u.path == "/api/layer" and self.allowed() and size <= 3 << 30:       # a picture or video from the person's computer, straight to a file
                p = E.work/("layer-in"+re.sub(r"[^\w.]", "", Path(q.get("name", ["x"])[0]).suffix)[:8])
                try:
                    with p.open("wb") as g:
                        while size > 0:
                            x = self.rfile.read(min(size, 1 << 20))
                            if not x: raise Oops("the file did not arrive")
                            g.write(x); size -= len(x)
                    o = json.loads(q["o"][0]); return self.out(200, dict(said=[E.do(dict(o, op="layer", path=str(p), name=Path(q["name"][0]).stem), "You")]))
                except Oops as x: self.close_connection = True; return self.out(400, dict(error=str(x)))
                except (KeyError, ValueError, TypeError, AttributeError) as x: self.close_connection = True; return self.out(400, dict(error=f"I don't understand this: {x}"))
                finally: p.unlink(missing_ok=True)
            if not self.allowed() or size > 80 << 20: self.close_connection = True; return self.out(403, dict(error="not allowed"))
            body = self.rfile.read(size)
            try:
                if u.path == "/api/do":
                    o = json.loads(body); o = o if isinstance(o, list) else [o]; r = [E.do(x, "Claude" if self.headers.get("X-Key") else "You") for x in o]; return self.out(200, dict(said=r))
                if u.path == "/api/music":
                    p = E.work/"music-in"; p.write_bytes(body); m = E.music(p); m["name"] = Path(q.get("name", ["Music"])[0]).stem[:60]; p.unlink()
                    with E.lock: E.back.append(json.dumps(E.s)); E.s["music"] = m; E.save(); E.mark("You", "music", dict(ui="music"))
                    return self.out(200, m)
                if u.path == "/api/draw":
                    t = E.work/"out"; t.mkdir(exist_ok=True)
                    if body[:8] != b"\x89PNG\r\n\x1a\n": raise Oops("not a picture")
                    (t/f"c{int(q['i'][0])}.png").write_bytes(body); return self.out(200, {})
                if u.path == "/api/save":
                    if E.busy and E.busy["state"] in ("sound", "picture"): raise Oops("it is already saving")
                    plan = json.loads(body)["plan"]; E.busy = dict(pct=0, state="sound")
                    if not plan: raise Oops("nothing to draw")
                    def go():
                        try: E.export(plan)
                        except (Exception, SystemExit) as x: E.busy = dict(pct=0, state="failed", error=str(x))
                    threading.Thread(target=go, daemon=True).start(); return self.out(200, {})
                if u.path == "/api/stop": self.out(200, {}); threading.Thread(target=srv.shutdown, daemon=True).start(); return
                self.out(404, dict(error="not here"))
            except Oops as x: self.out(400, dict(error=str(x)))
            except (KeyError, ValueError, TypeError, IndexError, AttributeError) as x: self.out(400, dict(error=f"I don't understand this: {x}"))
    srv = ThreadingHTTPServer(("127.0.0.1", int(os.environ.get("EDITOR_PORT", 0))), H); srv.daemon_threads = True; port = srv.server_address[1]; f = E.work/"running.json"
    fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600); os.write(fd, json.dumps(dict(port=port, key=key, pid=os.getpid())).encode()); os.close(fd)
    try: srv.serve_forever()
    finally: f.unlink(missing_ok=True)

def call(video, path, data=None):
    try: r = json.loads((folder(video)/"running.json").read_text())
    except OSError: stop(f"the editor isn't running for {video.name}. Start it with: editor.py open \"{video}\"")
    q = urllib.request.Request(f"http://127.0.0.1:{r['port']}{path}", data=None if data is None else json.dumps(data).encode(), headers={"X-Key": r["key"]})
    try: return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(q, timeout=300).read().decode(), r
    except urllib.error.HTTPError as x: stop(json.loads(x.read()).get("error", "failed"))
    except (urllib.error.URLError, ConnectionError): return None, r

def main():
    a = sys.argv[1:]
    if len(a) < 2 or a[0] not in ("open", "state", "do", "stop", "serve"): sys.exit(__doc__)
    for o in (sys.stdout, sys.stderr): o.reconfigure(encoding="utf-8")
    video = Path(a[1]).expanduser().resolve()
    if not video.is_file(): stop(f"no video at {video}")
    if a[0] == "serve": return serve(video)
    if a[0] == "open":
        for t in ("ffmpeg", "ffprobe"):
            if not tool(t): stop(f"{t} is missing. Mac: brew install ffmpeg. Windows: winget install ffmpeg. Linux: apt install ffmpeg")
        w = folder(video); w.mkdir(exist_ok=True); st = video.stat(); i = json.loads((w/"info.json").read_text(encoding="utf-8")) if (w/"info.json").exists() and (w/"project.json").exists() else None
        if i and (i["size"], i["mtime"]) != (st.st_size, st.st_mtime): stop(f"{video.name} changed since the last edit. Rename or move the folder {w.name} to start new.")
        if i and (w/"running.json").exists() and call(video, "/api/state")[0]: pass
        else:
            if not i:
                try: _, words = prepare(video, w)
                except Oops as x: stop(str(x))
                write(w/"project.json", dict(words=words, next=0, cuts=[], captions=dict(on=False, style="yellow", size=1, y=.74, words=3), zooms=[], titles=[], layers=[], look=dict(light=0, color=0), levels=dict(voice=1, music=.35), music=None, notes=[]))
            (w/"running.json").unlink(missing_ok=True); log = open(w/"editor.log", "ab"); subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "serve", str(video)], stdin=subprocess.DEVNULL, stdout=log, stderr=log, **({"creationflags": 0x00000208} if os.name == "nt" else {"start_new_session": True}))
            for _ in range(100):
                if (w/"running.json").exists() and (w/"running.json").stat().st_size: break
                time.sleep(.1)
            else: stop(f"the editor did not start, see {w/'editor.log'}")
        r = json.loads((w/"running.json").read_text()); url = f"http://127.0.0.1:{r['port']}/?key={r['key']}"
        if "--quiet" not in a: webbrowser.open(url)
        print(f"The editor is open: {url}\nOnly this computer can reach it. The edit is saved in {w.name}, the original is never changed."); return
    if a[0] == "state": t, _ = call(video, "/api/state"); print(t or "the editor is not running")
    if a[0] == "do":
        if len(a) < 3: stop("what should change?")
        t, _ = call(video, "/api/do", json.loads(a[2] if a[2] != "-" else sys.stdin.read())); print("\n".join(json.loads(t)["said"]) if t else "the editor is not running")
    if a[0] == "stop": call(video, "/api/stop", {}); print("stopped")
if __name__ == "__main__": main()
