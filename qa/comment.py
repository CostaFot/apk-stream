#!/usr/bin/env python3
"""Puts merge.py's comment on a pull request, or updates the one it put there
before, so a re-run leaves one comment and not two (COS-432).

    GITHUB_TOKEN=... GITHUB_REPOSITORY=owner/name comment.py PR COMMENT.md

The comment is found again by the marker on its first line (merge.MARK).
GITHUB_API_URL (https://api.github.com) is set by a runner, GitHub
Enterprise's included. The token needs pull-requests: write. Prints the
comment's address. Standard library only.
"""

import json
import os
import sys
import urllib.error
import urllib.request

from merge import MARK

LIMIT = 65000                   # GitHub refuses a comment over 65,536 characters


def api(method, path, body=None):
    req = urllib.request.Request(
        os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/") + path,
        data=None if body is None else json.dumps(body).encode(), method=method,
        headers={"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
                 "Accept": "application/vnd.github+json", "Content-Type": "application/json",
                 "X-GitHub-Api-Version": "2022-11-28"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        sys.exit(f"GitHub said {e.code} to {method} {path}: {e.read().decode(errors='replace')[:300]}")


def main(argv):
    if len(argv) != 3 or not argv[1].isdigit():
        sys.exit(__doc__)
    pr, repo = argv[1], os.environ["GITHUB_REPOSITORY"]
    with open(argv[2], encoding="utf-8") as f:
        body = f.read()
    if len(body) > LIMIT:
        body = body[:LIMIT].rsplit("\n", 1)[0] + "\n\n</details>\n\nCut short: the rest is in the run's merged report.\n"
    mine, page = None, 1
    while mine is None:
        comments = api("GET", f"/repos/{repo}/issues/{pr}/comments?per_page=100&page={page}")
        mine = next((c for c in comments if c.get("body", "").startswith(MARK)), None)
        if len(comments) < 100:
            break
        page += 1
    if mine:
        done = api("PATCH", f"/repos/{repo}/issues/comments/{mine['id']}", {"body": body})
    else:
        done = api("POST", f"/repos/{repo}/issues/{pr}/comments", {"body": body})
    print(done["html_url"])


if __name__ == "__main__":
    main(sys.argv)
