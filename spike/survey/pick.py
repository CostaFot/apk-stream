#!/usr/bin/env python3
"""Read F-Droid's index-v2.json: say how much of the catalogue apksim could
even install (x86_64 only, no 32-bit x86), then pick a seeded sample to run.

  pick.py INDEX.json [--n 60] [--games 30] [--max-mb 40] [--seed 384] > sample.tsv

Per package it takes the newest version apksim can run: no native code, or
x86_64 among its ABIs. The sample is that version's APK.
"""
import argparse, json, random, sys

ap = argparse.ArgumentParser()
ap.add_argument("index")
ap.add_argument("--n", type=int, default=60, help="apps that are not games")
ap.add_argument("--games", type=int, default=30)
ap.add_argument("--max-mb", type=float, default=40)
ap.add_argument("--seed", type=int, default=384)
a = ap.parse_args()

pkgs = json.load(open(a.index))["packages"]

def newest(versions, ok=lambda v: True):
    vs = [v for v in versions.values() if ok(v)]
    return max(vs, key=lambda v: v["manifest"]["versionCode"]) if vs else None

def runnable(v):
    nc = v["manifest"].get("nativecode") or []
    return not nc or "x86_64" in nc

stats = {"packages": 0, "no_native": 0, "x86_64": 0, "arm_only": 0, "x86_only32": 0,
         "installable": 0}
pool = []
for name, p in pkgs.items():
    if not p.get("versions"):
        continue
    stats["packages"] += 1
    latest = newest(p["versions"])
    nc = latest["manifest"].get("nativecode") or []
    if not nc:
        stats["no_native"] += 1
    elif "x86_64" in nc:
        stats["x86_64"] += 1
    elif "x86" in nc:
        stats["x86_only32"] += 1
    else:
        stats["arm_only"] += 1
    v = newest(p["versions"], runnable)
    stats["installable"] += bool(v)
    # keyboard language packs are data for another app, with nothing to launch
    if not v or "languagepack" in name:
        continue
    m = v["manifest"]
    pool.append({
        "package": name,
        "versionCode": m["versionCode"],
        "file": v["file"]["name"].lstrip("/"),
        "sha256": v["file"]["sha256"],
        "mb": v["file"]["size"] / 1e6,
        "native": ",".join(m.get("nativecode") or []) or "-",
        "minSdk": m.get("usesSdk", {}).get("minSdkVersion", 0),
        "game": any(c.endswith("Game") or c == "Games"
                    for c in p["metadata"].get("categories") or []),
        "categories": ",".join(p["metadata"].get("categories") or []) or "-",
        "name": (p["metadata"].get("name") or {}).get("en-US", name),
    })

n = stats["packages"]
print(f"# {n} packages; newest version: {stats['no_native']} no native code, "
      f"{stats['x86_64']} with x86_64, {stats['arm_only']} ARM only, "
      f"{stats['x86_only32']} 32-bit x86 but no x86_64; "
      f"{stats['installable']} have some version apksim can install "
      f"({100 * stats['installable'] / n:.0f}%)", file=sys.stderr)

rng = random.Random(a.seed)
small = [x for x in pool if x["mb"] <= a.max_mb]
games = [x for x in small if x["game"]]
other = [x for x in small if not x["game"]]
print(f"# pool under {a.max_mb:g} MB: {len(games)} games, {len(other)} others",
      file=sys.stderr)
sample = rng.sample(games, min(a.games, len(games))) + rng.sample(other, min(a.n, len(other)))

cols = ["package", "versionCode", "file", "sha256", "mb", "native", "minSdk", "game", "categories", "name"]
print("\t".join(cols))
for x in sorted(sample, key=lambda x: (not x["game"], x["package"])):
    x = dict(x, mb=f"{x['mb']:.1f}", game="game" if x["game"] else "app")
    print("\t".join(str(x[c]) for c in cols))
