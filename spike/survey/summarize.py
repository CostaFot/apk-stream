#!/usr/bin/env python3
"""Turn survey.sh's output into one row per APK.

  summarize.py SAMPLE.tsv OUTDIR > results.tsv

Verdicts: runs (still up at the timeout and something on screen), blank (up,
but the screen is one colour), crash, anr, no-start, no-result. The reason
column is the first line that says why: the Java exception, the fatal signal
and the library it hit, or apksim's own complaint.
"""
import collections, csv, os, re, sys

sample, outdir = sys.argv[1], sys.argv[2]
meta = {}
with open(sample) as f:
    for row in csv.DictReader(f, delimiter="\t"):
        meta[f"{row['package']}_{row['versionCode']}"] = row

def read(path):
    try:
        with open(path, errors="replace") as f:
            return f.read()
    except FileNotFoundError:
        return ""

def reason(code, out, err):
    if code == 1:
        causes = re.findall(r"Caused by: ([^\n]*)", err)
        if causes:
            return causes[-1].strip()[:160]
        m = re.search(r"FATAL EXCEPTION.*?\n(?:.*?\n)*?.*?([\w.$]+(?:Exception|Error)\b[^\n]*)", err)
        if m:
            return m.group(1).strip()[:160]
        m = re.search(r"Fatal signal (\d+) \((\w+)\)", err)
        if m:
            top = re.search(r"#00 pc \w+\s+\S*/([\w.+-]+\.so)", err)
            app = re.search(r"#\d+ pc \w+\s+\S*/data/app/\S*/([\w.+-]+\.so)", err)
            where = top.group(1) if top else "?"
            if app and app.group(1) != where:
                where += f" (called from {app.group(1)})"
            return f"{m.group(2)} in {where}"
        m = re.search(r"([\w.$]+(?:Exception|Error)\b[^\n]*)", err)
        return m.group(1).strip()[:160] if m else "?"
    if code == 2:
        if "no-launcher-activity" in out:
            return "no launcher activity: nothing to start"
        for line in (out + err).splitlines():
            if re.search(r"error|cannot|can't|couldn't|not |unsupported|failed", line, re.I):
                return line.strip()[:160]
        return "?"
    if code == 3:
        m = re.search(r"DROIDSIM-RUN anr .*?main_top=(\S+)", out)
        return f"main thread stuck in {m.group(1) if m else '?'}"
    return ""

rows = []
unimpl = collections.Counter()
for name in sorted(os.listdir(outdir)):
    d = os.path.join(outdir, name)
    m = meta.get(name, {})
    ex = read(os.path.join(d, "exit")).split()
    out, err = read(os.path.join(d, "out.log")), read(os.path.join(d, "err.log"))
    screen = read(os.path.join(d, "screen.txt")).strip()
    code = int(ex[0]) if ex else None
    first = re.search(r"first-content .*?since_start_ms=(\d+)", out)
    dom = re.search(r"dominant=([\d.]+) colours=(\d+)", screen)
    if code is None:
        verdict = "no-result"
    elif code == 124:
        verdict = "blank" if dom and int(dom.group(2)) <= 4 else "runs"
    else:
        verdict = {0: "exited", 1: "crash", 2: "no-start", 3: "anr"}.get(code, f"exit-{code}")
    seen = set(re.findall(r"DROIDSIM-UNIMPL(?:-\w+)? ([^\s(:]+)", err + out))
    unimpl.update(seen)
    rows.append({
        "package": m.get("package", name), "kind": m.get("game", "?"),
        "native": m.get("native", "?"), "exit": code if code is not None else "",
        "verdict": verdict,
        "first_frame_s": f"{int(first.group(1)) / 1000:.1f}" if first else "",
        "screen": screen, "gms": "gms" if "com.google.android.gms" in err + out else "",
        "webview": "webview" if re.search(r"WebView(Chromium|Factory)|chromium:", err) else "",
        "landscape": "landscape" if re.search(r"display-changed .*rotation=(90|270)", out) else "",
        "reason": reason(code, out, err),
    })

cols = list(rows[0])
print("\t".join(cols))
for r in rows:
    print("\t".join(str(r[c]) for c in cols))

v = collections.Counter((r["kind"], r["verdict"]) for r in rows)
print(f"# {len(rows)} APKs: " + ", ".join(f"{k[0]} {k[1]} {n}" for k, n in sorted(v.items())),
      file=sys.stderr)
print("# unimplemented, by how many apps hit it: " +
      ", ".join(f"{k} {n}" for k, n in unimpl.most_common(25)), file=sys.stderr)
