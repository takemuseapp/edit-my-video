#!/usr/bin/env python3
"""Edit a talking video. Run: edit.py tools|words|cuts|look|build|check (see SKILL.md)."""
import argparse, difflib, functools, hashlib, json, math, os, re, shutil, struct, subprocess, sys, wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
try: import numpy as np
except ImportError: sys.exit("STOP: numpy is missing (python3 -m pip install numpy, in a virtual environment if this Python asks for one)")
for o in (sys.stdout, sys.stderr): o.reconfigure(encoding="utf-8")
np.seterr(all="ignore")
SR = 48000
STYLE = {"text": "#FFFFFF", "edge": "#000000", "accent": "#FFD60A", "on_accent": "#000000"}
FONT = Path(__file__).resolve().parent.parent/"fonts/Inter-Black.otf"
STEPS = ["clean", "captions", "animations", "zoom", "color", "sound", "final"]
GRADE = ("lutyuv=y='clip(val-0.18*219/(2*PI)*sin(2*PI*(val-16)/219)+0.5,16,235)'"
         ":u='clip(128+(val-128)*1.09+0.5,16,240)'"
         ":v='clip(128+(val-128)*if(lt(val,128),1.35,1.08)+0.5,16,240)'")

def die(m): sys.exit("STOP: " + m)
def run(cmd, cwd=None, ok=False):
    r = subprocess.run([str(c) for c in cmd], cwd=cwd, capture_output=True)
    if r.returncode and not ok: die(f"{cmd[0]} failed: {r.stderr.decode(errors='replace')[-900:]}")
    return r
@functools.lru_cache(None)
def ffmpeg():
    """An ffmpeg that can draw text. The usual one from Homebrew cannot, ffmpeg-full can."""
    exe = ".exe" if os.name == "nt" else ""
    found = [os.environ.get("FFMPEG"), shutil.which("ffmpeg")]+[f"{d}/opt/ffmpeg-full/bin/ffmpeg" for d in ("/opt/homebrew", "/usr/local", "/home/linuxbrew/.linuxbrew")]
    found = [Path(f) for f in found if f and Path(f).exists()]
    for f in found:
        t = subprocess.run([str(f), "-hide_banner", "-filters"], capture_output=True, text=True).stdout
        if all(re.search(rf" {x} ", t) for x in ("ass", "drawtext", "perspective", "ebur128")) and f.with_name("ffprobe"+exe).exists():
            v = re.search(r"version n?(\d+)", subprocess.run([str(f), "-version"], capture_output=True, text=True).stdout)
            return str(f), str(f.with_name("ffprobe"+exe)), int(v[1]) if v else 99
    die("this ffmpeg cannot draw text on video. On a Mac: brew install ffmpeg-full" if found else "ffmpeg is missing")
def ff(*a, cwd=None): return run([ffmpeg()[0], "-v", "error", "-y", *a], cwd)
def raw(args, dtype, cwd=None): return np.frombuffer(ff(*args, "-", cwd=cwd).stdout, dtype)
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def db(x): return 10 ** (x / 20)
def norm(t): return re.sub(r"[^a-z0-9]", "", t.lower())

# ---------- source ----------
def probe(p):
    j = json.loads(run([ffmpeg()[1], "-v", "error", "-show_streams", "-show_format", "-of", "json", p]).stdout)
    v = next((s for s in j["streams"] if s["codec_type"] == "video"), None)
    if not v or not any(s["codec_type"] == "audio" for s in j["streams"]): die("the file needs a picture and sound")
    return v, float(j["format"]["duration"])

def prepare(video, work):
    """A steady copy to work from: fixed frame rate, upright, normal colours. The original is only read."""
    video, work = Path(video).resolve(), Path(work); work.mkdir(parents=True, exist_ok=True)
    info = work / "source.json"
    if info.exists():
        s = json.loads(info.read_text(encoding="utf-8"))
        if s["video"] == str(video):
            if sha(video) != s["sha"]: die("the original changed since we started; use a new work folder")
            return s
        die("this work folder belongs to another video")
    v, dur = probe(video)
    a, b = map(int, v["avg_frame_rate"].split("/")); f = a / max(b, 1)
    fps = min([24, 25, 30, 50, 60], key=lambda x: abs(x - f))
    vf = [f"fps={fps}"]
    if v.get("color_transfer") in ("smpte2084", "arib-std-b67"):
        vf.append("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv")
    vf += ["scale='if(gt(iw,ih),min(iw,1920),min(iw,1080))':-2", "format=yuv420p"]
    ff("-i", video, "-map", "0:v:0", "-map", "0:a:0", "-vf", ",".join(vf), "-af", "aresample=48000:async=1:first_pts=0",
       "-ac", "2", "-c:v", "libx264", "-crf", "10", "-preset", "fast", "-c:a", "pcm_s16le", work / "base.mov")
    b, dur = probe(work / "base.mov")
    g = raw(["-i", work / "base.mov", "-an", "-vf", "scale=90:160,crop=90:100:0:0,format=gray", "-f", "rawvideo"], np.uint8).reshape(-1, 9000)
    d = np.r_[0, np.abs(np.diff(g.astype(np.int16), axis=0)).mean(1)]
    jumps = [i for i in range(1, len(d)) if d[i] > 11 and d[i] > 1.6 * max([d[k] for k in range(max(1, i-5), min(len(d), i+6)) if k != i] or [0])]
    s = dict(video=str(video), sha=sha(video), fps=fps, w=int(b["width"]), h=int(b["height"]), frames=len(g), duration=len(g)/fps, jumps=jumps)
    info.write_text(json.dumps(s, indent=1), encoding="utf-8"); return s

def tools():
    home = Path.home(); names = [shutil.which("whisper-cli"), shutil.which("whisper-cpp"), str(home/".local/bin/whisper-cli")]
    w = next((c for c in [os.environ.get("WHISPER_CLI"), *names] if c and Path(c).exists()), None)
    if not w: die("whisper-cli (whisper.cpp) is missing")
    dirs = [home/".cache/whisper.cpp", home/".local/share/whisper.cpp/models", home/"whisper.cpp/models"]
    m = [Path(os.environ["WHISPER_MODEL"])] if os.environ.get("WHISPER_MODEL") else [f for d in dirs for x in ("base.en", "small.en", "medium.en") for f in [d/f"ggml-{x}.bin"] if f.exists()]
    if not m or not m[0].exists(): die("the English speech model is missing: ggml-base.en.bin goes in "+str(dirs[0]))
    return w, m[0]
def cmd_tools(a):
    f, _, v = ffmpeg(); w, m = tools(); print(f"ok: ffmpeg {v} at {f}\nok: {w}\nok: {m}")

# ---------- words ----------
def whisper(wav, out, rate=1.0):
    w, m = tools(); name = re.search(r"ggml-(.+)\.bin", m.name).group(1)
    run([w, "-m", m, "-f", wav, "-ojf", "-of", out, "-dtw", name, "-nfa", "-bs", "5", "-t", "2"])
    W = []
    for s in json.loads(Path(f"{out}.json").read_text(encoding="utf-8", errors="replace"))["transcription"]:
        for t in s["tokens"]:
            x = t["text"]
            if x.startswith("[_") or not x.strip(): continue
            if x[0] == " " or not W: W.append(dict(text=x.strip(), t=t["t_dtw"]/100*rate, p=t["p"]))
            else: W[-1]["text"] += x; W[-1]["p"] = min(W[-1]["p"], t["p"]) if norm(x) else W[-1]["p"]
    for x in W: x["text"] = re.sub(r'["\u201c\u201d]', "", x["text"])
    return [x for x in W if norm(x["text"])]

def levels(work):
    x = raw(["-i", Path(work)/"base.mov", "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le"], np.float32)
    n = len(x)//160; e = 20*np.log10(np.sqrt((x[:n*160].reshape(n, 160)**2).mean(1))+1e-6)
    return np.convolve(np.pad(e, 1, mode="edge"), [.25, .5, .25], "valid")

def cmd_words(a):
    s = prepare(a.video, a.work); work = Path(a.work)
    def listen(r):
        ff("-i", work/"base.mov", "-vn", "-ac", "1", "-ar", "16000", "-af", f"atempo={r}", work/f"s{r}.wav")
        return whisper(work/f"s{r}.wav", work/f"s{r}", r)
    with ThreadPoolExecutor(3) as pool: ps = list(pool.map(listen, (1.0, .7, .5)))   # three speeds at once
    main = ps[0]
    if not main: die("no English speech found")
    for w in main: w["other"] = [w["t"]]; w["miss"] = []
    for p in ps[1:]:
        sm = difflib.SequenceMatcher(None, [norm(w["text"]) for w in main], [norm(w["text"]) for w in p], autojunk=False)
        for op, i, j, k, l in sm.get_opcodes():
            for n in range(i, j):
                if op == "equal": main[n]["other"].append(p[k+n-i]["t"])
                else: main[n]["miss"].append(" ".join(w["text"] for w in p[k:l]) or "nothing")
    e = levels(work); floor = np.percentile(e, 8); loud = np.percentile(e, 92)
    thr = max(floor + 8, loud - 24); on = e > thr
    runs = []                                       # stretches of sound (10 ms steps), small holes closed
    i = 0
    while i < len(on):
        if on[i]:
            j = i
            while j < len(on) and on[j]: j += 1
            if j - i >= 7:                          # shorter is a click or a breath
                if runs and i - runs[-1][1] < 9: runs[-1][1] = j
                else: runs.append([i, j])
            i = j
        else: i += 1
    number = lambda w: bool(re.search(r"\d", w["text"]))    # "$2,500" is one word here but several when spoken
    prev = -1.0
    for n, w in enumerate(main):
        t = float(np.median(w["other"])); w["t"] = max(t, prev + .03); prev = w["t"]
    prev = -1.0
    for n, w in enumerate(main):
        t = w["t"]; pt = main[n-1]["t"] if n else -1
        ons = [r[0]/100 for r in runs if max(pt + .04, t - .4 if n and number(main[n-1]) else 0) < r[0]/100 <= t + .12]
        if ons: st = ons[-1]
        else:
            lo, hi = max(pt + .05, t - .22), max(t + .01, pt + .06)
            k = np.arange(int(lo*100), max(int(hi*100), int(lo*100)+1)+1); k = k[k < len(e)]
            st = k[np.argmin(e[k] + 60*np.abs(k/100-(t-.06)))]/100 if len(k) else t
        w["start"] = round(max(st, prev + .02), 2); prev = w["start"]
    for n, w in enumerate(main):
        nx = main[n+1]["start"] if n+1 < len(main) else s["duration"]
        r = [q for q in runs if q[0]/100 < nx and q[1]/100 > w["start"] + .03]
        end = min(nx, r[0][1]/100 if r else w["start"] + .25)
        for q in r[1:]:                             # a stop inside a word, not a pause
            if q[0]/100 - end < (.5 if number(w) else .16) and q[0]/100 < nx - .08: end = min(nx, q[1]/100)
        w["end"] = round(max(end, w["start"]+.04), 2)
        why = []
        if w["miss"]: why.append("another pass heard: " + " / ".join(sorted(set(w["miss"]))))
        if w["p"] < .55: why.append("low confidence")
        if max(w["other"])-min(w["other"]) > .12: why.append("time uncertain")
        w["unsure"] = "; ".join(why)
    out = [dict(i=n, text=w["text"], heard=w["text"], start=w["start"], end=w["end"], unsure=w["unsure"]) for n, w in enumerate(main)]
    (work/"words.json").write_text("[\n" + ",\n".join(" "+json.dumps(w, ensure_ascii=False) for w in out) + "\n]\n", encoding="utf-8")
    print(f"{s['w']}x{s['h']}, {s['fps']} fps, {s['duration']:.2f} s, {len(out)} words\n")
    for w in out: print(f"{w['i']:4} {w['start']:7.2f}-{w['end']:<7.2f} {w['text']}" + (f"   ⚠ {w['unsure']}" if w["unsure"] else ""))
    lone = [r for r in runs if r[1]-r[0] >= 12 and not any(w["start"] < r[1]/100 and w["end"] > r[0]/100 for w in out)]
    (work/"sounds.json").write_text(json.dumps([[r[0]/100, r[1]/100] for r in runs]))
    if lone: print("\nSound without a word (breath, um, noise?):", ", ".join(f"{r[0]/100:.2f}-{r[1]/100:.2f}" for r in lone))
    if s["jumps"]: print("Picture jumps already in the original at:", ", ".join(f"{j/s['fps']:.2f}" for j in s["jumps"]))

# ---------- cuts ----------
def timeline(plan, s, W):
    fps, seg = s["fps"], []
    mp, pad = plan.get("max_pause", .5), .1
    for a, b in plan["takes"]:
        if not 0 <= a <= b < len(W): die(f"take {a}-{b} is outside the words 0-{len(W)-1}")
        cur = [W[a]["start"]-pad, None]
        for i in range(a, b):
            if W[i+1]["start"]-W[i]["end"] > mp:
                seg.append((cur[0], W[i]["end"]+pad)); cur = [W[i+1]["start"]-pad, None]
        seg.append((cur[0], W[b]["end"]+pad))
    K = []
    for i, (x, y) in enumerate(seg):
        # never reach into a neighbouring word that is not kept
        before = [w["end"] for w in W if w["end"] <= x+pad+.001]; after = [w["start"] for w in W if w["start"] >= y-pad-.001]
        x = max(x, before[-1] if before else 0, 0); y = min(y, after[0] if after else s["duration"], s["duration"])
        K.append([math.floor(x*fps+.001), min(math.ceil(y*fps-.001), s["frames"])])
    K = [k for n, k in enumerate(K) if k[1] > k[0]]
    V = [list(k) for k in K]                        # the picture may switch a few frames off the sound,
    for n, (a, b) in enumerate(K):                  # so a jump in the original falls exactly on our cut
        for j in s["jumps"]:
            if a < j <= a + 5 and n: V[n][0] = j; V[n-1][1] += j-a
            elif b - 5 <= j < b and n+1 < len(K) and V[n+1][0]-(b-j) >= 0: V[n][1] = j; V[n+1][0] -= b-j
    cuts, t = [], 0
    for v in V[:-1]: t += v[1]-v[0]; cuts.append(t)
    return K, V, cuts, sum(b-a for a, b in K)

def to_new(K, fps, t, inside=None):
    o = 0
    for a, b in K:
        if a-.51 <= t*fps <= b+.51: return min(max(t*fps-a, 0), b-a)+o
        o += b-a
    die(f"time {t} was cut away")

def load(planfile):
    planfile = Path(planfile).resolve(); plan = json.loads(planfile.read_text(encoding="utf-8")); work = planfile.parent
    s = json.loads((work/"source.json").read_text(encoding="utf-8")); W = json.loads((work/"words.json").read_text(encoding="utf-8"))
    if sha(s["video"]) != s["sha"]: die("the original video changed")
    return plan, work, s, W

def cmd_cuts(a):
    plan, work, s, W = load(a.plan); K, V, cuts, total = timeline(plan, s, W); fps = s["fps"]
    print(" #    from      to   length  what goes"); prev, n = 0, 0
    for x, y in K + [[s["frames"], None]]:
        if x > prev:
            n += 1; gone = [w["text"] for w in W if w["start"] >= prev/fps-.05 and w["end"] <= x/fps+.05]
            last = [w["text"] for w in W if w["end"] <= prev/fps+.01][-3:]
            print(f"{n:2} {prev/fps:7.2f} {x/fps:7.2f} {(x-prev)/fps:7.2f}   " + ("words: "+" ".join(gone) if gone else f"pause after \"{' '.join(last)}\"" if last else "start"))
        elif x < prev: print("   (parts are put in a new order here)")
        prev = y or 0
    snd = json.loads((work/"sounds.json").read_text())
    for (_, x), (y, _) in zip(K, K[1:]):            # a pause must be silent
        lost = [(max(p, x/fps), min(q, y/fps)) for p, q in snd if y > x and min(q, y/fps)-max(p, x/fps) > .1]
        words = any(w["start"] >= x/fps-.05 and w["end"] <= y/fps+.05 for w in W)
        if lost and not words: print("⚠ this pause has sound in it, maybe a word:", ", ".join(f"{p:.2f}-{q:.2f}" for p, q in lost))
    print(f"{s['duration']:.2f} s becomes {total/fps:.2f} s")
    print("stays: " + " | ".join(" ".join(w["text"] for w in W if w["start"] >= x/fps-.01 and w["end"] <= y/fps+.05) for x, y in K))

# ---------- text ----------
def fontname(p):
    """The family name inside a .ttf or .otf file."""
    d = Path(p).read_bytes(); n = struct.unpack(">H", d[4:6])[0]
    for i in range(n):
        tag, _, at, _ = struct.unpack(">4sIII", d[12+i*16:28+i*16])
        if tag != b"name": continue
        _, count, text = struct.unpack(">HHH", d[at:at+6])
        for k in range(count):
            plat, _, _, name, size, off = struct.unpack(">6H", d[at+6+k*12:at+18+k*12])
            if name == 1 and plat in (0, 3): return d[at+text+off:at+text+off+size].decode("utf-16-be")
    die(f"cannot read the font {p}; it must be a .ttf or .otf file")
def ass(c):                                         # #RRGGBB as the subtitle format wants it
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", c): die(f"a color looks like #1A2B3C, not {c}")
    return f"&H{c[5:7]}{c[3:5]}{c[1:3]}&".upper()
def look(plan, work, s):
    """Colors and letters: ours, or the ones in the plan. The font is copied to the work folder."""
    c = dict(STYLE, **plan.get("style", {})); f = Path(c.get("font", FONT)).expanduser()
    f = f if f.is_absolute() else Path(s["video"]).parent/f
    if not f.exists(): die(f"font not found: {f}")
    (work/"fonts").mkdir(exist_ok=True); shutil.copy(f, work/"fonts"/f.name)
    return dict({k: ass(c[k]) for k in STYLE}, font=fontname(f))
def head(w, h, st):
    return ("[Script Info]\nScriptType: v4.00+\nPlayResX: %d\nPlayResY: %d\nWrapStyle: 2\nScaledBorderAndShadow: yes\n[V4+ Styles]\n"
            "Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding\n"
            "Style: C,%s,86,%s,%s,%s,%s,0,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1\n"
            "[Events]\nFormat: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text\n") % (w, h, st["font"], st["text"], st["text"], st["edge"], st["edge"])
def esc(t): return t.replace("\\", "").replace("{", "(").replace("}", ")")
def spaced(t, fs):                                  # a little extra room, or narrow letters make two words look like one
    return esc(t).replace(" ", "{\\fsp%.1f} {\\fsp0}" % (fs*.07))

class Measure:
    """Real size of a text, by drawing it. Sizes scale with the font size."""
    def __init__(self, work, st): self.work, self.st, self.c = work, st, {}
    def add(self, texts):
        new = [t for t in dict.fromkeys(texts) if t not in self.c]
        if not new: return
        ev = "".join("Dialogue: 0,%s,%s,C,,0,0,0,,{\\pos(1300,100)\\fs100}%s\n" % (tm(i, 10), tm(i+1, 10), spaced(t, 100)) for i, t in enumerate(new))
        (self.work/"m.ass").write_text(head(2600, 200, dict(self.st, text="&HFFFFFF&", edge="&H000000&"))+ev, encoding="utf-8")
        f = raw(["-f", "lavfi", "-i", f"color=black:s=2600x200:r=10:d={len(new)/10+.05}", "-vf", "ass=m.ass:fontsdir=fonts,format=gray", "-frames:v", len(new), "-f", "rawvideo"], np.uint8, self.work).reshape(-1, 200, 2600)
        for t, g in zip(new, f):
            x = np.where((g > 90).any(0))[0]; self.c[t] = (x[-1]-x[0]+1)/100 if len(x) else .3
    def w(self, t, fs): self.add([t]); return self.c[t]*fs
CAP = .605                                          # height of a capital letter / font size

def tm(fr, fps):
    t = max(0, fr/fps - (.25/fps if fr else 0)); return "%d:%02d:%05.2f" % (t//3600, t//60 % 60, t % 60)

def group(W, idx, K, fps):
    """Captions of 2-4 words that never mix two sentences and never cross a cut."""
    runs, cur = [], []
    segof = lambda i: next((n for n, (a, b) in enumerate(K) if a-1 <= W[i]["start"]*fps <= b), -1)
    for i in idx:
        if cur and (i != cur[-1]+1 or segof(i) != segof(cur[-1]) and len(cur) > 1 or re.search(r"[.?!][\"')]*$", W[cur[-1]]["text"])): runs.append(cur); cur = []
        cur.append(i)
    if cur: runs.append(cur)
    out = []
    weak = {"a", "an", "the", "of", "to", "and", "is", "in", "on", "for", "with", "my", "your", "at", "or", "but"}
    tail = {"it", "me", "him", "her", "them", "us"}      # belongs to the word before it
    for r in runs:
        best = {0: (0, [])}
        for j in range(1, len(r)+1):
            opts = []
            for n in range(1, min(4, j)+1):
                g = r[j-n:j]; txt = " ".join(W[i]["text"] for i in g); size = len(txt.split())
                c = {1: 6, 2: 1, 3: 0, 4: 1}.get(size, 5*(size-4))
                c += max(0, len(txt)-24)*.6 + 1.5*(j-n > 0 and norm(W[g[0]]["text"]) in tail) + 2.5*sum(1 for i in g[:-1] if W[i]["text"][-1] in ",;:")
                c += .8*(norm(W[g[-1]]["text"]) in weak and j < len(r)) + 3*sum(1 for i in g[:-1] if W[i+1]["start"]-W[i]["end"] > .45)
                opts.append((best[j-n][0]+c, best[j-n][1]+[g]))
            best[j] = min(opts, key=lambda o: o[0])
        out += best[len(r)][1]
    return out

def upper(W, ids): return " ".join(W[i]["text"] for i in ids).upper()

def layout(plan, work, s, W):
    K, V, cuts, total = timeline(plan, s, W); fps, w, h = s["fps"], s["w"], s["h"]; u = min(w, h)/720
    kept = [i for a, b in plan["takes"] for i in range(a, b+1)]
    if len(set(kept)) != len(kept): die("a word is in two takes")
    st = {i: round(to_new(K, fps, W[i]["start"])) for i in kept}; en = {i: to_new(K, fps, W[i]["end"]) for i in kept}
    order = {i: n for n, i in enumerate(kept)}
    Z = plan.get("zone", [.70, .92]); LOOK = look(plan, work, s); M = Measure(work, LOOK); L, info, notes = [], [], []
    ev = lambda layer, a, b, t: L.append("Dialogue: %d,%s,%s,C,,0,0,0,,%s" % (layer, tm(a, fps), tm(b, fps), t))
    span = lambda r: list(range(r[0], r[-1]+1)); used = set(); A = []
    for n, a in enumerate(plan.get("animations", [])):
        a = dict(a); a["ids"] = span(a["words"]); a["above"] = span(a["above"]) if a.get("above") else []
        for i in a["ids"]+a["above"]+[a.get("until", a["words"][-1])]:
            if i not in st: die(f"animation {n+1}: word {i} is not in the takes")
        if used & set(a["ids"]+a["above"]): die(f"animation {n+1} shares words with another")
        used |= set(a["ids"]+a["above"])
        a["from"] = st[a["ids"][0]]; last = a.get("until", a["ids"][-1]); a["to"] = round(en[last]+.07*fps)
        nx = [c for c in cuts if 0 <= c-en[last] <= .35*fps]
        a["to"] = nx[0] if nx else min(a["to"], total)
        after = kept[order[last]+1] if order[last]+1 < len(kept) else None
        if after is not None: a["to"] = min(a["to"], max(st[after], a["from"]+1))
        a["begin"] = min([a["from"]]+[st[i] for i in a["above"]]); A.append(a)
    A.sort(key=lambda a: a["begin"])
    for p, q in zip(A, A[1:]):
        if q["begin"] < p["to"]:
            p["to"] = q["begin"]; notes.append(f"'{upper(W, p['ids'])}' goes away early, at {q['begin']/fps:.2f} s, because '{upper(W, q['ids'])}' starts there")
        if p["to"] <= p["from"]: die("two animations are on top of each other")
    caps = [span(c) for c in plan["captions"]] if plan.get("captions") else group(W, [i for i in kept if i not in used], K, fps)
    miss = set(kept)-used-{i for c in caps for i in c}
    if miss: die(f"words without a caption: {sorted(miss)}")
    C = []
    for c in caps:
        if any(i in used for i in c): die(f"caption {c} repeats animated words")
        C.append(dict(ids=c, a=st[c[0]], b=min(round(en[c[-1]]+.13*fps), total)))
    starts = sorted([c["a"] for c in C]+[a["begin"] for a in A])
    for c in C:
        nx = next((x for x in starts if x > c["a"]), None)
        if nx is not None and nx-c["b"] < .2*fps and not any(c["b"] <= k <= nx for k in cuts) or nx is not None and nx < c["b"]: c["b"] = nx
        cut = next((k for k in cuts if en[c["ids"][-1]]-1 <= k < c["b"]), None)
        if cut: c["b"] = cut
        c["b"] = max(c["b"], c["a"]+2); c["text"] = upper(W, c["ids"])
    M.add([c["text"] for c in C]+[upper(W, a["ids"]) for a in A]+[x for c in C for x in c["text"].split()])
    cx = w/2
    def lines(t, fs, one):
        ws = t.split()
        if one or len(ws) == 1 or M.w(t, fs) <= .7*w and len(t) <= 14: L_ = [t]
        else: L_ = min(([" ".join(ws[:k]), " ".join(ws[k:])] for k in range(1, len(ws))), key=lambda p: max(M.w(x, fs) for x in p))
        return L_, min(fs, fs*.92*w/max(M.w(x, fs)+14*u for x in L_))
    def caption(c, y, fs, one, k=1.0):
        L_, f = lines(c["text"], fs, one); f *= k; bord = 7*u*k
        for n, x in enumerate(L_): ev(0, c["a"], c["b"], "{\\pos(%.1f,%.1f)\\fs%.1f\\bord%.1f}%s" % (cx, y+(n-(len(L_)-1)/2)*f, f, bord, spaced(x, f)))
        half = ((len(L_)-1)*f+CAP*f)/2+bord; info.append(dict(kind="caption", text=c["text"], a=c["a"], b=c["b"], top=y-half, bottom=y+half, width=max(M.w(x, f) for x in L_)+2*bord))
    for a in A:
        z = a.get("zone", Z); zt, zh = z[0]*h, (z[1]-z[0])*h; big = upper(W, a["ids"]).rstrip(".,;:!?") if a["type"] != "big" else upper(W, a["ids"]).rstrip(".,;:")
        slot = [c for c in C if a["from"] <= c["a"] < a["to"]]; b, e = a["from"], a["to"]; gap = 15*u
        if a["type"] == "box": fs = 116*u; tilt = a.get("tilt", 4); one = False
        elif a["type"] == "big":
            fs = 130*u; ws = big.split(); rows = [big] if len(big) <= 9 or len(ws) == 1 else min(([" ".join(ws[:k]), " ".join(ws[k:])] for k in range(1, len(ws))), key=lambda p: max(M.w(x, fs) for x in p)); one = True
            fs = min(fs, fs*.84*w/max(M.w(x, fs) for x in rows))
        elif a["type"] == "count":
            one = True; v = a["value"]; pre, suf = a.get("prefix", ""), a.get("suffix", ""); dec = len(str(v).split(".")[1]) if isinstance(v, float) else 0
            fmt = lambda x: f"{pre}{x:,.{dec}f}{suf}"; M.add(list("0123456789")+list(set(fmt(v))-{" "}))
            cell = lambda ch, f: (max(M.w(d, f) for d in "0123456789") if ch.isdigit() else .28*f if ch == " " else M.w(ch, f))+.055*f
            fs = min(156*u, 156*u*.9*w/sum(cell(ch, 156*u) for ch in fmt(v)))
        else: die(f"unknown animation type {a['type']}")
        capfs = (86 if a["type"] == "box" else 78)*u
        cap_h = (max(((len(lines(c["text"], capfs, one)[0])-1)*capfs+CAP*capfs) for c in slot)+14*u) if slot else 0
        ab_h = (CAP*58*u+12*u) if a["above"] else 0
        if a["type"] == "box":
            bw = min(M.w(big, fs)+2*58*u, .88*w); fs = min(fs, fs*(bw-2*40*u)/M.w(big, fs)); bh = fs*1.19; rise = bw/2*math.sin(math.radians(abs(tilt))); mid = bh+2*rise
        elif a["type"] == "big": mid = (len(rows)-1)*fs*.88+CAP*fs+16*u+34*u
        else: mid = CAP*fs*1.12+20*u+.13*fs
        H = ab_h+mid+cap_h+gap*((ab_h > 0)+(cap_h > 0)); k = min(1.0, zh/H); y = zt+(zh-H*k)/2
        if k < .6: die(f"not enough room for '{big}': its zone is {z[1]-z[0]:.2f} high and needs at least {.6*H/h+.005:.2f} ({H/h:.2f} for full size). Give it a taller zone, or shorter captions while it stays, or no small words above")
        fs *= k; top = y
        if ab_h:
            ev(1, a["begin"], e, "{\\pos(%.1f,%.1f)\\fs%.1f\\bord%.1f}%s" % (cx, y+ab_h*k/2, 58*u*k, 6*u*k, spaced(upper(W, a["above"]), 58*u*k))); y += (ab_h+gap)*k
        if a["type"] == "box":
            bw *= k; bh *= k; rise *= k; cy = y+rise+bh/2; R = .13*bh; q = .45*R
            path = ("m %.0f 0 l %.0f 0 b %.0f 0 %.0f %.0f %.0f %.0f l %.0f %.0f b %.0f %.0f %.0f %.0f %.0f %.0f l %.0f %.0f b %.0f %.0f 0 %.0f 0 %.0f l 0 %.0f b 0 %.0f %.0f 0 %.0f 0" %
                    (R, bw-R, bw-q, bw, q, bw, R, bw, bh-R, bw, bh-q, bw-q, bh, bw-R, bh, R, bh, q, bh, bh-q, bh-R, R, q, q, R))
            th = math.radians(tilt)
            rot = lambda X, Y: "%.0f %.0f" % (cx+(X-cx)*math.cos(th)+(Y-cy)*math.sin(th), cy-(X-cx)*math.sin(th)+(Y-cy)*math.cos(th))
            def box(p, r, clip):
                ev(1, p, r, "{\\an7\\pos(%.1f,%.1f)\\org(%.1f,%.1f)\\frz%s\\1c%s%s\\p1}%s" % (cx-bw/2, cy-bh/2, cx, cy, tilt, LOOK["accent"], clip, path))
                ev(2, p, r, "{\\pos(%.1f,%.1f)\\org(%.1f,%.1f)\\frz%s\\fs%.1f\\1c%s%s}%s" % (cx, cy, cx, cy, tilt, fs, LOOK["on_accent"], clip, spaced(big, fs)))
            n = max(3, min(round(.27*fps), e-b-1))
            for i in range(n):
                X = cx-bw/2+bw*(.1+.9*(i/n)**.5); x0, y0, y1 = cx-bw/2-4, cy-bh/2-4, cy+bh/2+4
                box(b+i, b+i+1, "\\clip(m %s l %s %s %s)" % (rot(x0, y0), rot(X, y0), rot(X, y1), rot(x0, y1)))
            box(b+n, e, ""); wide = bw*math.cos(th)+bh*abs(math.sin(th)); a["snd"] = [("whoosh", b/fps, 0)]; y += mid*k
        elif a["type"] == "big":
            y0 = y+8*u*k+CAP*fs/2; pop = "\\fscx74\\fscy74\\t(0,200,0.6,\\fscx100\\fscy100)"
            for n, x in enumerate(rows): ev(1, b, e, "{\\pos(%.1f,%.1f)\\fs%.1f\\bord%.1f%s}%s" % (cx, y0+n*fs*.88, fs, 8*u*k, pop, spaced(x, fs)))
            bw = max(M.w(x, fs) for x in rows); ly = y0+(len(rows)-1)*fs*.88+CAP*fs/2+8*u*k+16*u*k; xa, xb = max(cx-bw*.54, 8), min(cx+bw*.54, w-8); up, dn = [], []
            for i in range(41):                     # one uneven pen stroke, thin at the end
                p = i/40; X = xa+(xb-xa)*p; Y = ly+u*k*(6-9*p-7*math.sin(math.pi*p)+3.6*math.sin(7.3*p+.6)+1.6*math.sin(17*p)); q = p*1.12+.05
                t_ = u*k*((3+6.2*math.sin(math.pi*q)**.6 if q < 1 else 3)+.8*math.sin(11*p+1)); up.append((X, Y-t_)); dn.append((X+3*u, Y+t_))
            path = "m "+" l ".join("%.0f %.0f" % q for q in up+dn[::-1]); ls = st[a["ids"][-1]]; ls = max(ls, b+round(.2*fps)) if len(a["ids"]) == 1 else ls; ls = min(ls, e-2)
            clip = "\\clip(%.0f,%.0f,%.0f,%.0f)" % (xa-20, ly-50*u, xa, ly+50*u); full = "\\clip(%.0f,%.0f,%.0f,%.0f)" % (xa-20, ly-50*u, xb+25, ly+50*u)
            ev(2, ls, e, "{\\an7\\pos(0,0)\\bord%.1f\\1c%s%s\\t(0,400,0.8,%s)\\p1}%s" % (4*u*k, LOOK["accent"], clip, full, path)); wide = bw*1.08; a["snd"] = [("pop", b/fps, 0), ("marker", ls/fps, 0)]; y += mid*k
        else:
            cy = y+10*u*k+CAP*fs*1.12/2; land = max(b+3, min(round(en[a["ids"][-1]]), e-2)); vals = []
            def num(p, r, x):
                t = fmt(x); cs = [cell(ch, fs) for ch in t]; X = cx-sum(cs)/2
                for ch, c in zip(t, cs):
                    if ch != " ":
                        for layer, col, bd in ((3, LOOK["edge"], 10*u*k), (4, LOOK["accent"], 0)): ev(layer, p, r, "{\\pos(%.1f,%.1f)\\fs%.1f\\bord%.1f\\1c%s}%s" % (X+c/2, cy, fs, bd, col, esc(ch)))
                    X += c
            for fr in range(b, land):               # slows down as it lands, never shows the end value early
                x = v*(1-(1-(fr-b)/(land-b))**1.7); x = round(x, dec) if dec else int(x)
                if not dec and x > 9999 and v % 1000 == 0: x = min(x//1000*1000+(fr*377+123) % 1000, v-1)
                vals.append(x); num(fr, fr+1, x)
            num(land, e, v); wide = sum(cell(ch, fs) for ch in fmt(v))+20*u*k; a["snd"] = [("tick", f/fps, (f-b)/(land-b)) for f in range(b, land, max(2, round(fps/15)))]+[("ding", land/fps, 0)]; a["land"] = land; y += mid*k
        info.append(dict(kind=a["type"], text=big, a=a["begin"], b=e, top=top, bottom=y, width=wide))
        for c in slot: c["done"] = True; c["b"] = min(c["b"], e); caption(c, y+(gap+cap_h/2)*k, capfs, one, k)
    for c in C:
        if not c.get("done"): caption(c, (Z[0]+Z[1])/2*h, 86*u, False)
    zooms = []
    if plan.get("zoom", True):
        for a in A: zooms.append([a["from"]-max(1, round(.03*fps)), a["to"]])
        lastcap = C[-1]["a"] if C else None
        if plan.get("zoom_end", True) and lastcap and (not zooms or lastcap > zooms[-1][1]): zooms.append([lastcap-2, total+99])
        for z in zooms:
            nx = [c for c in cuts if 0 <= c-z[1] <= .75*fps]; z.append(nx[0] if nx else None)
        for p, q in zip(zooms, zooms[1:]):          # no time to go back in between: stay in
            if q[0] < (p[2] or p[1]+.47*fps): p[1], p[2] = q[0], None; p.append("hold"); q.append("held")
    return dict(K=K, V=V, cuts=cuts, total=total, A=A, C=C, events=L, info=info, zooms=zooms, look=LOOK, notes=notes)

def zoom_filter(T, s, plan):
    if not T["zooms"]: return None
    fps = s["fps"]; N = "(in-1)"; g = max(3, round(.4*fps)); o = max(3, round(.47*fps)); amt = plan.get("zoom_amount", .10)
    S = lambda a, l: f"(clip(({N}-{a})/{l},0,1)*clip(({N}-{a})/{l},0,1)*(3-2*clip(({N}-{a})/{l},0,1)))"
    parts = []
    for z in T["zooms"]:
        p = "1" if "held" in z else S(z[0], g)
        if "held" in z: p = f"gte({N},{z[0]})"
        if "hold" in z: p += f"*lt({N},{z[1]})"
        elif z[2] is not None: p += f"*lt({N},{z[2]})"
        else: p += f"*(1-{S(z[1], o)})"
        parts.append(p)
    z = f"(1+{amt}*({'+'.join(parts)}))"; ax = plan.get("face_x", .5)*s["w"]; ay = (plan.get("zone", [.7])[0]-.045)*s["h"]
    l, r, t, b = f"{ax}-{ax}/{z}", f"{ax}+(W-{ax})/{z}", f"{ay}-{ay}/{z}", f"{ay}+(H-{ay})/{z}"
    return f"perspective=x0='{l}':y0='{t}':x1='{r}':y1='{t}':x2='{l}':y2='{b}':x3='{r}':y3='{b}':interpolation=cubic:sense=source:eval=frame"

# ---------- sound ----------
def lufs(p):
    e = run([ffmpeg()[0], "-hide_banner", "-nostats", "-i", p, "-vn", "-af", "ebur128=peak=true", "-f", "null", "-"]).stderr.decode()
    e = e[e.rindex("Summary"):]; return float(re.search(r"I:\s+(-?[\d.]+)", e)[1]), float(re.search(r"Peak:\s+(-?[\d.]+|-inf)", e)[1])
def wav(p, x):
    with wave.open(str(p), "wb") as f: f.setnchannels(2); f.setsampwidth(2); f.setframerate(SR); f.writeframes((np.clip(x, -1, 1)*32767).astype("<i2").tobytes())
def voice(work, s, T):
    x = raw(["-i", work/"base.mov", "-vn", "-ac", "2", "-ar", str(SR), "-f", "f32le"], np.float32).reshape(-1, 2).astype(float); out = []
    f = np.linspace(0, 1, SR//100)[:, None]
    for a, b in T["K"]:
        n = round((b-a)*SR/s["fps"]); y = x[round(a*SR/s["fps"]):][:n]; y = np.vstack([y, np.zeros((n-len(y), 2))]); y[:len(f)] *= f; y[-len(f):] *= f[::-1]; out.append(y)
    return np.vstack(out)
def effects(T, n):
    rng = np.random.default_rng(7); T_ = lambda d: np.arange(int(d*SR))/SR; nm = lambda x, pk: x/np.abs(x).max()*db(pk)
    def noise(d, lo, hi):
        k = int(d*SR); X = np.fft.rfft(rng.standard_normal(k)); q = np.maximum(np.fft.rfftfreq(k, 1/SR), 1)
        x = np.fft.irfft(X*np.exp(-.5*(np.log(q/np.sqrt(lo*hi))/(np.log(hi/lo)/2))**2), k); return x/np.abs(x).max()
    def make(kind, p):
        if kind == "whoosh": u = T_(.32)/.32; return nm((noise(.32, 300, 900)*(1-u)+noise(.32, 900, 3200)*u)*np.sin(np.pi*u**.75)**2, -17)
        if kind == "pop": t = T_(.14); return nm(np.sin(2*np.pi*np.cumsum(260+420*np.exp(-t*38))/SR)*np.exp(-t*32)*np.clip(t/.003, 0, 1), -14)
        if kind == "marker": u = T_(.4)/.4; return nm(noise(.4, 2200, 6000)*np.clip(u/.06, 0, 1)*np.clip((1-u)/.18, 0, 1)*(.65+.35*np.abs(np.sin(2*np.pi*(7*u+.6*u*u)))), -21)
        if kind == "tick": t = T_(.03); return nm(np.sin(2*np.pi*(900+900*p)*t)*np.exp(-t*190)*np.clip(t/.001, 0, 1), -22+2*p)
        t = T_(.65); return nm(sum(a*np.sin(2*np.pi*f*t)*np.exp(-t*k) for f, a, k in ((1318.5, 1, 7), (1975.5, .6, 9), (2637, .25, 13)))*np.clip(t/.003, 0, 1)*np.clip((.65-t)/.1, 0, 1), -16)
    y = np.zeros(n)
    for a in T["A"]:
        for kind, t, p in a["snd"]:
            i = round(t*SR); x = make(kind, p)[:max(0, n-i)]; y[i:i+len(x)] += x
    return y[:, None]
def mix(plan, work, s, T):
    v = voice(work, s, T); wav(work/"voice.wav", v); lv = lufs(work/"voice.wav")[0]; n = len(v); y = v.copy(); note = []
    if plan.get("music"):
        mp = Path(plan["music"]).expanduser(); mp = mp if mp.is_absolute() else Path(s["video"]).parent/mp
        if not mp.exists(): die(f"music not found: {mp}")
        m = raw(["-stream_loop", "-1", "-i", mp, "-t", f"{n/SR+.1:.3f}", "-vn", "-ac", "2", "-ar", str(SR), "-f", "f32le"], np.float32).reshape(-1, 2).astype(float)[:n]
        wav(work/"m.wav", m); g = lv-plan.get("music_below", 17)-lufs(work/"m.wav")[0]; t = np.arange(len(m))/SR
        y[:len(m)] += m*db(g)*(np.clip(t/.25, 0, 1)*np.clip((t[-1]-t)/.9, 0, 1)**1.3)[:, None]; note.append(f"music {plan.get('music_below', 17)} LU under the voice")
    if plan.get("sounds", True): y += effects(T, n)*db(lv+18.7); note.append("sounds: "+", ".join(f"{k} {t:.2f}" for a in T["A"] for k, t, _ in a["snd"] if k != "tick"))
    return y, "; ".join(note)

# ---------- build ----------
def freename(s, n, step, name=""):
    p = Path(s["video"]); base = f"{p.stem}{'-'+norm(name) if name else ''}-{n}-{step}"; out = p.parent/f"{base}.mp4"; k = 2
    while out.exists(): out = p.parent/f"{base}-v{k}.mp4"; k += 1
    return out
def cmd_build(a):
    plan, work, s, W = load(a.plan); T = layout(plan, work, s, W); fps = s["fps"]
    for want in a.steps:
        if want not in STEPS: die(f"steps are {STEPS}")
    for step in a.steps:
        n = STEPS.index(step); P = dict(T)
        if step == "captions":                      # plain captions first, so the animations stay a separate step
            q = dict(plan, animations=[]); q.pop("captions", None); P = layout(q, work, s, W)
        F = ["[0:v]split=%d%s" % (len(T["V"]), "".join(f"[i{i}]" for i in range(len(T["V"]))))]
        F += [f"[i{i}]trim=start_frame={x}:end_frame={y},setpts=PTS-STARTPTS[v{i}]" for i, (x, y) in enumerate(T["V"])]
        chain = ["null"]
        if n >= 4 and plan.get("color", True): chain.append(GRADE)
        if n >= 3 and zoom_filter(T, s, plan): chain.append(zoom_filter(T, s, plan))
        if n >= 1: (work/f"{step}.ass").write_text(head(s["w"], s["h"], T["look"])+"\n".join(P["events"])+"\n", encoding="utf-8"); chain.append(f"ass={step}.ass:fontsdir=fonts")
        F.append("".join(f"[v{i}]" for i in range(len(T["V"])))+f"concat=n={len(T['V'])}:v=1:a=0,"+",".join(chain)+",format=yuv420p[o]")
        (work/"graph.txt").write_text(";\n".join(F)); graph = "-/filter_complex" if ffmpeg()[2] >= 7 else "-filter_complex_script"
        note = ""
        if n >= 5: y, note = mix(plan, work, s, T); wav(work/"mix.wav", y); au = "mix.wav"
        else: wav(work/"voice.wav", voice(work, s, T)); au = "voice.wav"
        tmp = work/"out.mp4"
        enc = lambda af, vid: ff(*vid, "-i", au, "-map", "[o]" if len(vid) > 2 else "0:v", "-map", "1:a", *(["-c:v", "libx264", "-crf", "16", "-preset", "fast", "-frames:v", str(T["total"])] if len(vid) > 2 else ["-c:v", "copy"]), *af, "-c:a", "aac", "-b:a", "256k", "-ar", "48000", "-movflags", "+faststart", tmp, cwd=work)
        key = hashlib.sha256((s["sha"]+"".join(F).replace(f"ass={step}.ass", "")+(work/f"{step}.ass").read_text(encoding="utf-8") if n else s["sha"]+"".join(F)).encode()).hexdigest()[:12]
        first = work/f"pic-{key}.mp4"               # sound and final reuse the picture of the step before
        if not first.exists(): ff("-i", "base.mov", graph, "graph.txt", "-map", "[o]", "-frames:v", str(T["total"]), "-c:v", "libx264", "-crf", "16", "-preset", "fast", work/"new.mp4", cwd=work); os.replace(work/"new.mp4", first)
        if step == "final":
            g = -14-lufs(work/au)[0]
            for _ in range(6):
                enc(["-af", f"aresample=192000,volume={g:.2f}dB,alimiter=limit=0.785:attack=4:release=60:level=false:latency=1,aresample=48000"], ["-i", first]); I, tp = lufs(tmp)
                if abs(I+14) <= .15: break
                g += -14-I
            note += f"; loudness {I} LUFS, peak {tp} dB (raised {g:.1f} dB)"
        else: enc([], ["-i", first])
        out = freename(s, n+1, step, plan.get("name", "")); shutil.move(str(tmp), str(out))
        print(f"{step}: {out}  {T['total']/fps:.2f} s" + (f"  {note}" if note else ""))
    (work/"timeline.json").write_text(json.dumps(dict(cuts=T["cuts"], total=T["total"], info=T["info"]), indent=1, default=float))
    if sha(s["video"]) != s["sha"]: die("the original changed!")
    if max(STEPS.index(x) for x in a.steps) >= 1:
        print("\ntext on screen:")
        for x in T["notes"]: print("  NOTE", x)
        for i in sorted(T["info"], key=lambda i: i["a"]): print(f"  {i['a']/fps:6.2f}-{i['b']/fps:<6.2f} {i['kind']:8}{i['text']}")

# ---------- look and check ----------
def sheets(work, video, out, frames, fps, h, zone=None, per=10, cols=5):
    out = Path(out).resolve(); out.mkdir(parents=True, exist_ok=True); made = []; video = Path(video).resolve()
    (work/"fonts").mkdir(exist_ok=True); shutil.copy(FONT, work/"fonts/label.otf")
    rule = ",".join(f"drawbox=x=0:y=ih*{p/100}:w=iw:h=2:color={'yellow' if p % 10 == 0 else 'white@0.4'}:t=fill" + (f",drawtext=fontfile=fonts/label.otf:text='{p/100:.2f}':x=4:y=h*{p/100}-th-2:fontsize=h/42:fontcolor=yellow:box=1:boxcolor=black@0.6" if p % 10 == 0 else "") for p in range(50, 100, 5))
    for o in out.glob("sheet-*.png"): o.unlink()
    for n in range(0, len(frames), per):
        g = frames[n:n+per]; sel = "+".join(f"eq(n,{f})" for f in g); p = out/f"sheet-{n//per+1:02}.png"
        ff("-i", video, "-vf", f"select='{sel}'," + (rule+"," if zone else "") + "drawtext=fontfile=fonts/label.otf:text='%{pts\\:flt}':x=8:y=8:fontsize=h/30:fontcolor=white:box=1:boxcolor=black" + f",scale=-2:640,tile={min(cols, len(g))}x{math.ceil(len(g)/cols)}", "-fps_mode", "passthrough", "-frames:v", "1", p, cwd=work); made.append(str(p))
    return made
def cmd_look(a):
    plan, work, s, W = load(a.plan); K, V, cuts, total = timeline(plan, s, W); fps = s["fps"]; fr = []; n = 0
    for x, y in V:
        fr += [f for f in range(x, y) if (n+f-x) % round(a.every*fps) == 0]; n += y-x
    print("The lines are parts of the picture height. Look at these:"); print("\n".join(sheets(work, work/"base.mov", work/"look", fr, fps, s["h"], zone=True)))
def cmd_check(a):
    plan, work, s, W = load(a.plan); T = layout(plan, work, s, W); fps, tot = s["fps"], T["total"]; bad = []
    v, dur = probe(a.video); say = lambda ok, t: (print(("ok    " if ok else "WRONG ")+t), ok or bad.append(t))
    n = int(json.loads(run([ffmpeg()[1], "-v", "error", "-count_frames", "-select_streams", "v", "-show_entries", "stream=nb_read_frames", "-of", "json", a.video]).stdout)["streams"][0]["nb_read_frames"])
    say(n == tot and abs(dur-tot/fps) < .1, f"length {dur:.2f} s, {n} pictures (planned {tot})")
    I, tp = lufs(a.video); print(f"      loudness {I} LUFS, highest peak {tp} dB")
    if "-final" in Path(a.video).name: say(abs(I+14) <= .3 and tp < -1, "loudness is -14 with the peak under -1")
    H, w = s["h"], s["w"]
    for i in T["info"]:
        if i["top"] < 0 or i["bottom"] > H or i["width"] > w: say(False, f"'{i['text']}' does not fit in the picture")
    hit = [(p["text"], q["text"]) for x, p in enumerate(T["info"]) for q in T["info"][x+1:] if p["a"] < q["b"] and q["a"] < p["b"] and p["top"] < q["bottom"]-1 and q["top"] < p["bottom"]-1]
    say(not hit, "no text on other text" + (f": {hit}" if hit else ""))
    kept = [i for x, y in plan["takes"] for i in range(x, y+1)]
    shown = sorted([i for c in T["C"] for i in c["ids"]]+[i for q in T["A"] for i in q["ids"]+q["above"]]); say(shown == sorted(kept), f"all {len(kept)} words are on screen once")
    mixd = [c["text"] for c in T["C"] if any(re.search(r"[.?!][\"')]*$", W[i]["text"]) for i in c["ids"][:-1])]; say(not mixd, "no caption mixes two sentences"+(f": {mixd}" if mixd else ""))
    odd = [c["text"] for c in T["C"] if not 2 <= len(c["text"].split()) <= 4]; print("      captions not of 2-4 words: "+(", ".join(odd) if odd else "none"))
    ff("-i", a.video, "-vn", "-ac", "1", "-ar", "16000", work/"f.wav"); heard = [norm(x["text"]) for x in whisper(work/"f.wav", work/"f")]; want = [norm(W[i].get("heard", W[i]["text"])) for i in kept]
    real = [norm(W[i]["text"]) for i in kept]        # a corrected word may be heard either way
    diff = [(" ".join(want[i:j]), " ".join(heard[k:l])) for op, i, j, k, l in difflib.SequenceMatcher(None, want, heard, autojunk=False).get_opcodes() if op != "equal" and "".join(real[i:j]) != "".join(heard[k:l])]
    for x in T["notes"]: print("NOTE  "+x)
    print("ok    a new listen hears the same words" if not diff else "LOOK  a new listen differs, decide if it matters: "+"; ".join(f"planned '{x}', heard '{y}'" for x, y in diff))
    if zoom_filter(T, s, plan):
        q = dict(s, w=640, h=64); m = raw(["-f", "lavfi", "-i", f"color=black:s=640x64:r={fps}:d={tot/fps+.1},format=yuv420p,drawbox=x=90:w=4:h=64:c=white:t=fill,drawbox=x=546:w=4:h=64:c=white:t=fill", "-vf", zoom_filter(T, q, plan)+",crop=640:2:0:30,format=gray", "-frames:v", str(tot), "-f", "rawvideo"], np.uint8).reshape(-1, 2, 640)[:, 0].astype(float)
        m = np.where(m > 40, m-16, 0); x = np.arange(640); c = lambda z: (m[:, z]*x[z]).sum(1)/m[:, z].sum(1); d = np.abs(np.diff((c(slice(320, 640))-c(slice(0, 320)))/456)); lim = plan.get("zoom_amount", .1)*.45
        j = [int(i)+1 for i in np.where(d > lim)[0]]; stray = [i for i in j if i not in T["cuts"]]; near = [k for k in T["cuts"] if any(d[max(0, k-4):k-1] > .002)]
        say(not stray and not near, f"zoom resets only on a cut" + (f"; jumps at {[round(i/fps, 2) for i in stray]}, still moving before {[round(i/fps, 2) for i in near]}" if stray or near else ""))
    say(sha(s["video"]) == s["sha"], "the original is unchanged")
    fr = set(range(0, tot, round(fps/2)))|{tot-1}
    for k in T["cuts"]: fr |= {k-2, k-1, k, k+1}
    for c in T["C"]: fr.add((c["a"]+c["b"])//2)     # every caption at least once
    for q in T["A"]: fr |= {q["from"]+2, min(q["from"]+round(.3*fps), tot-1), q["to"]-1}
    print("\nNow look at every picture for text on the face or neck, words that run together, and skin:"); print("\n".join(sheets(work, a.video, work/"check", sorted(f for f in fr if 0 <= f < tot), fps, H)))
    sys.exit(1 if bad else 0)

if __name__ == "__main__":
    p = argparse.ArgumentParser(); q = p.add_subparsers(dest="c", required=True)
    q.add_parser("tools"); x = q.add_parser("words"); x.add_argument("video"); x.add_argument("work")
    x = q.add_parser("cuts"); x.add_argument("plan")
    x = q.add_parser("look"); x.add_argument("plan"); x.add_argument("--every", type=float, default=.5)
    x = q.add_parser("build"); x.add_argument("plan"); x.add_argument("steps", nargs="+")
    x = q.add_parser("check"); x.add_argument("plan"); x.add_argument("video")
    a = p.parse_args(); globals()["cmd_"+a.c](a)
