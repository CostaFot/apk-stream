#!/usr/bin/env python3
"""Several agents' reports as one: the same bug, reported by three agents in
three wordings, listed once (COS-432). Standard library only, no model.

    merge.py REPORT.json... [--out merged.json] [--comment comment.md]

Each REPORT is a file test.sh wrote, or a folder searched for report.json
files (a run's downloaded artifacts). Writes the merged report and the same
thing as markdown for a pull request comment; with neither flag, prints the
markdown.

Two bugs are the same bug when

- both are crashes with the same root exception (the last "Caused by", and
  its message when both quote one) or a stack frame in common, or both are
  the app not responding (ANR), or
- neither is a crash and the words of their titles and what happened overlap
  enough (SAME), rare words counting for more than common ones.

That is a guess made from words, so it leans towards leaving two entries: a
merged entry keeps every agent's title under "seen by", and a bug listed
twice costs less than one lost. The merged report is report.schema.json with
`seen_by` on each bug and `charters` for each agent's summary and run.
"""

import json
import math
import os
import re
import sys

MARK = "<!-- apk-stream-qa -->"         # how comment.sh finds the comment to update
SAME = 0.12     # from the first real reports: the same bug scored 0.14 to 0.30, others under 0.07
SEVERITY = ["crash", "major", "minor", "cosmetic"]
CONFIDENCE = ["high", "medium", "low"]
STOP = set("""the and for with that this from then but was were are has had have not its into
onto after before when while than over also app screen test shows show says said each all any one
two both back being been does did can could would should about there their them they what which
only still just more most some such very via per out off yes""".split())


def load(paths):
    files = []
    for p in paths:
        if os.path.isdir(p):
            for d, _, names in sorted(os.walk(p)):
                files += [os.path.join(d, n) for n in sorted(names) if n == "report.json"]
        else:
            files.append(p)
    reports = []
    for f in files:
        with open(f, encoding="utf-8") as fh:
            r = json.load(fh)
        r.setdefault("run", {}).setdefault("charter", os.path.basename(os.path.dirname(f)) or f)
        reports.append(r)
    return reports


# --- the same bug? ------------------------------------------------------------

def crash_of(bug):
    """What a crash is, from what the agent quoted: (exception, message,
    frames), with exception "ANR" for an app that stopped responding."""
    said = " ".join(str(bug.get(k, "")) for k in ("title", "actual", "evidence"))
    frames = set(re.findall(r"\bat ([\w$.]+\.[\w$<>]+)\s*\(", said)) | \
        set(re.findall(r"\bat ((?:[a-z_][\w$]*\.){2,}[\w$<>]+)", said))
    causes = re.findall(r"Caused by: ([\w$.]+)(?:: ([^\n/'\"]*(?:\"[^\"\n]*\")?))?", said)
    named = re.findall(r"\b((?:[\w$]+\.)*[A-Z]\w*(?:Exception|Error))\b(?:: ([^\n/]*))?", said)
    if causes or (named and not re.search(r"\bANR\b|not responding|stopped responding", said)):
        name, message = (causes or named)[-1 if causes else 0]
        return name.rsplit(".", 1)[-1], re.sub(r"\d+", "N", message).strip()[:80], frames
    if re.search(r"\bANR\b|not responding|stopped responding", said):
        return "ANR", "", frames
    return None


def same_crash(a, b):
    if not a or not b:
        return False
    if a[0] == b[0] and (not a[1] or not b[1] or a[1] == b[1]):
        return True
    return bool(a[2] & b[2]) and "ANR" not in (a[0], b[0])


def words(bug):
    said = f"{bug.get('title', '')} {bug.get('actual', '')}".lower()
    return {w[:5] for w in re.findall(r"[a-z]{3,}", said) if w not in STOP}


def groups(bugs):
    """Indexes of bugs, grouped: every bug in a group is the same as at least
    one other in it."""
    crashes = [crash_of(b) if b.get("severity") == "crash" else None for b in bugs]
    ws = [words(b) for b in bugs]
    seen = {}
    for w in ws:
        for x in w:
            seen[x] = seen.get(x, 0) + 1
    weight = {x: math.log((len(bugs) + 1) / n) for x, n in seen.items()}

    def same(i, j):
        if bugs[i].get("severity") == "crash" or bugs[j].get("severity") == "crash":
            return same_crash(crashes[i], crashes[j])
        union = sum(weight[x] for x in ws[i] | ws[j])
        return union > 0 and sum(weight[x] for x in ws[i] & ws[j]) / union >= SAME

    group = list(range(len(bugs)))
    for i in range(len(bugs)):
        for j in range(i):
            if group[i] != group[j] and same(i, j):
                old, new = group[i], group[j]
                group = [new if g == old else g for g in group]
    out = {}
    for i, g in enumerate(group):
        out.setdefault(g, []).append(i)
    return list(out.values())


# --- one report from several ----------------------------------------------------

def rank(order, value):
    return order.index(value) if value in order else len(order)


def merge(reports):
    found = [(r["run"]["charter"], b) for r in reports for b in r.get("bugs", [])]
    bugs = []
    for g in groups([b for _, b in found]):
        members = [found[i] for i in g]
        # The entry shown: the surest, and of those the one that quotes the most.
        charter, best = min(members, key=lambda m: (rank(CONFIDENCE, m[1].get("confidence")),
                                                    -len(str(m[1].get("evidence", "")))))
        bug = dict(best)
        bug["severity"] = min((b.get("severity") for _, b in members),
                              key=lambda s: rank(SEVERITY, s))
        bug["seen_by"] = [{"charter": c, "title": b.get("title", ""),
                           "confidence": b.get("confidence", "")}
                          for c, b in sorted(members, key=lambda m: m[0] != charter)]
        bugs.append(bug)
    bugs.sort(key=lambda b: (rank(SEVERITY, b["severity"]), rank(CONFIDENCE, b.get("confidence")),
                             -len(b["seen_by"])))

    def union(key):
        out = []
        for r in reports:
            out += [x for x in r.get(key, []) if x not in out]
        return out

    n, agents = len(bugs), len(reports)
    summary = (f"{agents} agent{'s' * (agents != 1)} tested and found "
               + (f"{n} bug{'s' * (n != 1)}." if n else "no bugs."))
    return {"summary": summary, "covered": union("covered"), "not_covered": union("not_covered"),
            "bugs": bugs, "not_bugs": union("not_bugs"),
            "charters": [{"charter": r["run"]["charter"], "summary": r.get("summary", ""),
                          "covered": r.get("covered", []), "not_covered": r.get("not_covered", []),
                          "run": r["run"]} for r in reports]}


# --- as a comment ---------------------------------------------------------------

def plain(s):
    """Text from an agent, safe in a line of markdown: no table breaks, no
    mentions, no HTML."""
    s = " ".join(str(s).split()).replace("|", "\\|").replace("<", "&lt;").replace(">", "&gt;")
    return re.sub(r"@(?=\w)", "@​", s)


def block(s):
    return "```text\n" + str(s).replace("```", "'''").strip() + "\n```"


def took(run):
    out = []
    if "seconds" in run:
        out.append(f"{int(run['seconds'] // 60)} min {int(run['seconds'] % 60)} s")
    if "turns" in run:
        out.append(f"{run['turns']} turns")
    if "cost_usd" in run:
        out.append(f"${run['cost_usd']:.2f}")
    return ", ".join(out)


def comment(merged, link=""):
    bugs, charters = merged["bugs"], merged["charters"]
    names = ", ".join(c["charter"] for c in charters)
    lines = [MARK, f"## QA: {merged['summary']}", ""]
    if bugs:
        lines += ["| | Bug | Seen by |", "|---|---|---|"]
        for b in bugs:
            lines.append(f"| **{b['severity']}**, {b.get('confidence', '?')} | {plain(b['title'])} | "
                         f"{', '.join(s['charter'] for s in b['seen_by'])} |")
        lines.append("")
        for b in bugs:
            lines += [f"<details><summary><b>{b['severity']}</b>: {plain(b['title'])}</summary>", ""]
            lines += [f"{i}. {plain(s)}" for i, s in enumerate(b.get("steps", []), 1)]
            lines += ["", f"**Expected:** {plain(b.get('expected', ''))}", "",
                      f"**Actual:** {plain(b.get('actual', ''))}", ""]
            if b.get("screen_size"):
                lines += [f"**Screen:** {plain(b['screen_size'])}", ""]
            lines += ["**Evidence:**", "", block(b.get("evidence", "")), ""]
            others = [s for s in b["seen_by"][1:]]
            lines.append(f"Reported by {b['seen_by'][0]['charter']}, confidence "
                         f"{b.get('confidence', '?')}." + (" Also seen by:" if others else ""))
            lines += [f"- {s['charter']}, as \"{plain(s['title'])}\" ({s['confidence']})"
                      for s in others]
            lines += ["", "</details>", ""]
    else:
        lines += [f"No bugs from {names}.", ""]
    lines += ["### What was tested", ""]
    for c in charters:
        lines += [f"<details><summary><b>{plain(c['charter'])}</b>: {took(c['run'])}</summary>", "",
                  plain(c["summary"]), ""]
        lines += ["Covered:", ""] + [f"- {plain(x)}" for x in c["covered"]] + [""]
        if c["not_covered"]:
            lines += ["Not covered:", ""] + [f"- {plain(x)}" for x in c["not_covered"]] + [""]
        lines += ["</details>", ""]
    if merged["not_bugs"]:
        lines += ["<details><summary>Not bugs: limits of the phone</summary>", ""]
        lines += [f"- {plain(x)}" for x in merged["not_bugs"]] + ["", "</details>", ""]
    cost = sum(c["run"].get("cost_usd", 0) for c in charters)
    foot = f"{len(charters)} agent{'s' * (len(charters) != 1)}"
    if cost:
        foot += f", ${cost:.2f}"
    lines.append(f"<sub>{foot}. {link}</sub>" if link else f"<sub>{foot}.</sub>")
    return "\n".join(lines) + "\n"


def main(argv):
    args, flags = [], {}
    it = iter(argv[1:])
    for a in it:
        if a in ("--out", "--comment", "--link"):
            flags[a] = next(it, "")
        else:
            args.append(a)
    if not args:
        sys.exit(__doc__)
    reports = load(args)
    if not reports:
        sys.exit(f"No report.json in {' '.join(args)}.")
    merged = merge(reports)
    text = comment(merged, flags.get("--link", ""))
    if "--out" in flags:
        with open(flags["--out"], "w", encoding="utf-8") as f:
            json.dump(merged, f, indent=2, ensure_ascii=False)
            f.write("\n")
    if "--comment" in flags:
        with open(flags["--comment"], "w", encoding="utf-8") as f:
            f.write(text)
    if "--out" not in flags and "--comment" not in flags:
        print(text, end="")
    else:
        print(merged["summary"])


if __name__ == "__main__":
    main(sys.argv)
