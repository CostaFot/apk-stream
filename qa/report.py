#!/usr/bin/env python3
"""test.sh's two jobs that need JSON, with the standard library.

    report.py schema SCHEMA
        The schema as the agent gets it: report.schema.json without `run`,
        which test.sh fills in.

    report.py write SCHEMA AGENT_OUT REPORT CHARTER SECONDS [AGENT_REPORT]
        Finds the agent's report, checks it against the schema, adds `run`
        and writes REPORT. Prints a few lines of markdown about it. Exits 1,
        saying why, when there is no report or it doesn't follow the schema.

The agent's report is AGENT_REPORT if the agent wrote that file, or else its
stdout (AGENT_OUT): the report itself as JSON, or what `claude -p
--output-format json` prints, which has the report in `structured_output`
and the run's turns, cost and tokens beside it.
"""

import json
import re
import sys

TYPES = {"object": dict, "array": list, "string": str, "boolean": bool,
         "number": (int, float), "integer": int}


def check(value, schema, where="report"):
    """What's wrong with value, as a list of lines. Covers what the report's
    schema uses: type, required, properties, items, enum."""
    kind = schema.get("type")
    if kind and (not isinstance(value, TYPES[kind]) or
                 (kind in ("number", "integer") and isinstance(value, bool))):
        return [f"{where} should be {kind}, is {type(value).__name__}"]
    wrong = []
    if "enum" in schema and value not in schema["enum"]:
        wrong.append(f"{where} is {value!r}, should be one of {', '.join(schema['enum'])}")
    if isinstance(value, dict):
        wrong += [f"{where}.{k} is missing" for k in schema.get("required", []) if k not in value]
        for k, sub in schema.get("properties", {}).items():
            if k in value:
                wrong += check(value[k], sub, f"{where}.{k}")
    if isinstance(value, list) and "items" in schema:
        for i, item in enumerate(value):
            wrong += check(item, schema["items"], f"{where}[{i}]")
    return wrong


def parsed(text):
    """The JSON in an agent's answer: all of it, a fenced block, or the last
    line that is an object (a tool that logs before it answers)."""
    text = text.strip()
    fenced = re.search(r"```(?:json)?\s*\n(.*?)\n```", text, re.S)
    for candidate in [text] + ([fenced.group(1)] if fenced else []) + text.splitlines()[::-1]:
        try:
            value = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    return None


def find(agent_out, agent_report):
    """(the report, claude's envelope or {})."""
    try:
        out = parsed(open(agent_out, encoding="utf-8", errors="replace").read())
    except OSError:
        out = None
    envelope = out if out and out.get("type") == "result" else {}
    try:
        with open(agent_report, encoding="utf-8") as f:
            return json.load(f), envelope
    except (OSError, TypeError, ValueError):
        pass
    if envelope:
        if envelope.get("is_error"):
            why = envelope.get("subtype")
            sys.exit("The agent failed" + (f" ({why})" if why not in (None, "success") else "")
                     + f": {str(envelope.get('result'))[:500]}")
        report = envelope.get("structured_output")
        if report is None and isinstance(envelope.get("result"), str):
            report = parsed(envelope["result"])
        return report, envelope
    return out, {}


def run(envelope, charter, seconds):
    out = {"charter": charter, "seconds": round(float(seconds), 1)}
    if "num_turns" in envelope:
        out["turns"] = envelope["num_turns"]
    if "total_cost_usd" in envelope:
        out["cost_usd"] = round(envelope["total_cost_usd"], 4)
    models = envelope.get("modelUsage") or {}
    if models:                              # the one that did the work, not a helper
        out["model"] = max(models, key=lambda m: models[m].get("costUSD", 0))
    u = envelope.get("usage") or {}
    if u:
        out["tokens"] = {"input": u.get("input_tokens", 0), "output": u.get("output_tokens", 0),
                         "cache_read": u.get("cache_read_input_tokens", 0),
                         "cache_write": u.get("cache_creation_input_tokens", 0)}
    return out


def said(report):
    r = report["run"]
    took = f"{int(r['seconds'] // 60)} min {int(r['seconds'] % 60)} s"
    if "turns" in r:
        took += f", {r['turns']} turns"
    if "cost_usd" in r:
        took += f", ${r['cost_usd']:.2f}"
    if "tokens" in r:
        t = r["tokens"]
        took += (f" ({t['input']:,} tokens in, {t['output']:,} out, "
                 f"{t['cache_read']:,} read from cache, {t['cache_write']:,} written to it)")
    lines = [f"### {r['charter']}", "", report["summary"], "", took, ""]
    for b in report["bugs"]:
        lines.append(f"- **{b['severity']}**, confidence {b['confidence']}: {b['title']}")
    if not report["bugs"]:
        lines.append("No bugs reported.")
    lines.append(f"\nCovered {len(report['covered'])}, not covered "
                 f"{len(report.get('not_covered', []))}, not bugs {len(report['not_bugs'])}.")
    return "\n".join(lines)


def main(argv):
    if len(argv) == 3 and argv[1] == "schema":
        schema = json.load(open(argv[2]))
        schema["properties"].pop("run", None)
        print(json.dumps(schema))
        return
    if len(argv) not in (7, 8) or argv[1] != "write":
        sys.exit(__doc__)
    schema_file, agent_out, dest, charter, seconds = argv[2:7]
    schema = json.load(open(schema_file))
    report, envelope = find(agent_out, argv[7] if len(argv) == 8 else None)
    if not isinstance(report, dict):
        sys.exit(f"The agent left no report: nothing in {agent_out} reads as one.")
    report.pop("run", None)
    wrong = check(report, schema)
    if wrong:
        sys.exit("The report doesn't follow the schema:\n  " + "\n  ".join(wrong))
    report["run"] = run(envelope, charter, seconds)
    with open(dest, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print(said(report))


if __name__ == "__main__":
    main(sys.argv)
