#!/usr/bin/env python3
"""Register the requests that the owner approved. No AI is involved: it is a
plain script that a GitHub Actions workflow (register-approved.yml) runs.

The request worker lists the approved requests that are not registered yet
(process_request.py describes the worker's API and its environment variables).
For each one register_event.py reads the article again and adds the event to
registered_events.json. With --push the change is committed and pushed to main,
and only then the outcome is written back to the worker:

  registered  the event is on main
  duplicate   the same event was registered before
  failed      the article no longer passes the check, or it could not be
              checked in MAX_ATTEMPTS tries
  retry       the article or the trade data could not be read for now; the
              request stays in the list and a later run tries it again

Someone else can push to main at the same time. When a push is refused, the
events of this run are registered again on top of the new main.

If the run ends after the push but before the outcome is written, the next run
finds the event in the registry and records "duplicate".

Usage:
  register_approved.py           # check only: changes, pushes and writes nothing
  register_approved.py --push    # what the workflow runs

--push resets the local main branch to origin/main, so it refuses to start in a
checkout that has local changes, unpushed commits or another branch.

The repository and its Actions logs are public. The request key is a credential,
so only a short hash of it is printed.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time

from process_request import (
    CHECK_FAILED, CHECK_LIMIT, DEFAULT_BASE, MAX_ATTEMPTS, MAX_PER_RUN,
    RUN_LIMIT, BAD_URL, Api, ApiError, article_url, run_check, write_once)

HERE = os.path.dirname(os.path.abspath(__file__))
REGISTRY = "registered_events.json"
PUSH_TRIES = 3


class GitError(Exception):
    pass


def git(repo, *args):
    p = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True)
    if p.returncode:
        raise GitError(f"git {args[0]} failed: {p.stderr.strip()[:300]}")
    return p.stdout.strip()


def refuse_reason(repo):
    """Why --push must not run in this checkout, or None."""
    if git(repo, "rev-parse", "--abbrev-ref", "HEAD") != "main":
        return "not on the main branch"
    if git(repo, "status", "--porcelain", "--untracked-files=no"):
        return "the checkout has local changes"
    git(repo, "fetch", "-q", "origin", "main")
    if git(repo, "rev-list", "FETCH_HEAD..HEAD"):
        return "main has commits that are not pushed"
    return None


def register(item, args):
    """Register one approved request in the local registry (or only check it).
    Returns the outcome to report: {status, event_id | reason, reason_ko}."""
    url = article_url(item)
    if url is None:
        return {"status": "failed", "reason": BAD_URL["reason"], "reason_ko": BAD_URL["reason_ko"]}
    path = os.path.join(args.repo, REGISTRY)
    with open(path, encoding="utf-8") as f:
        before = f.read()
    code, result = None, None
    try:
        code, result = run_check(url, args.script, path, args.data, lambda steps: None,
                                 dry_run=not args.push)
    except Exception as e:  # one odd request must not stop the run
        result = {"reason": type(e).__name__}
    result = result or {}
    if code == 0 and result.get("ok") and result.get("id"):
        return {"status": "registered", "event_id": result["id"]}
    with open(path, "w", encoding="utf-8") as f:
        f.write(before)  # a check that was stopped may have left half a file
    reason = result.get("reason") or ("time_limit" if code is None else f"exit_{code}")
    if code == 3 and reason == "duplicate":
        return {"status": "duplicate"}
    if code == 3 and reason not in ("stage_network", "stage_http"):
        return {"status": "failed", "reason": reason, "reason_ko": result.get("reason_ko", "")}
    if int(item.get("attempts") or 0) + 1 >= MAX_ATTEMPTS:
        return {"status": "failed", "reason": reason,
                "reason_ko": result.get("reason_ko") or CHECK_FAILED["reason_ko"]}
    return {"status": "retry", "reason": reason}


def register_all(items, args):
    """Returns {key: outcome}. Requests that no time was left for are absent."""
    deadline = time.monotonic() + RUN_LIMIT - CHECK_LIMIT
    outcomes, todo = {}, items
    for attempt in range(1, PUSH_TRIES + 1):
        if args.push:
            git(args.repo, "fetch", "-q", "origin", "main")
            git(args.repo, "reset", "-q", "--hard", "FETCH_HEAD")
        for item in todo:
            outcomes.pop(item["key"], None)
        for item in todo:
            if time.monotonic() > deadline:
                break
            outcomes[item["key"]] = register(item, args)
        todo = [i for i in todo if outcomes.get(i["key"], {}).get("status") == "registered"]
        if not args.push or not todo:
            return outcomes
        ids = [outcomes[i["key"]]["event_id"] for i in todo]
        git(args.repo, "add", REGISTRY)
        git(args.repo, "commit", "-q", "-m", "Register approved event " + ", ".join(ids))
        try:
            git(args.repo, "push", "-q", "origin", "HEAD:refs/heads/main")
            return outcomes
        except GitError as e:
            print(f"push {attempt} of {PUSH_TRIES}: {e}", file=sys.stderr)
    git(args.repo, "reset", "-q", "--hard", "FETCH_HEAD")
    for item in todo:  # nothing reached main, so nothing is reported as registered
        outcomes[item["key"]] = {"status": "not_pushed", "reason": "push refused"}
    return outcomes


def report(api, key, outcome, summary):
    """Write the outcome to the worker."""
    if outcome["status"] == "retry":
        try:
            api.registration(key, {"status": "retry"})
        except ApiError as e:
            summary["report"] = str(e)
    elif outcome["status"] != "not_pushed":
        note = {}
        if not write_once(api.registration, key, outcome, note) and note.get("outcome") == "error":
            summary["report"] = note["reason"]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--push", action="store_true",
                    help="commit and push the registered events, and report the outcomes")
    ap.add_argument("--max", type=int, default=MAX_PER_RUN, metavar="N",
                    help=f"handle at most N requests per run (default {MAX_PER_RUN})")
    ap.add_argument("--repo", default=HERE, help="the checkout that holds " + REGISTRY)
    ap.add_argument("--script", default=os.path.join(HERE, "register_event.py"))
    ap.add_argument("--data", help="trade data: a file or the URL of an analysis-index.json "
                                   "(default: the one the site publishes)")
    args = ap.parse_args(argv)

    token = os.environ.get("REQUEST_API_TOKEN", "")
    if not token:
        print("set REQUEST_API_TOKEN", file=sys.stderr)
        return 2
    base = (os.environ.get("REQUEST_API_BASE") or DEFAULT_BASE).rstrip("/")
    api = Api(base, token)
    args.data = args.data or re.sub(r"/api$", "", base) + "/analysis-index.json"
    try:
        items = api.approved()[:max(args.max, 0)]
    except ApiError as e:
        print(f"cannot read approved requests: {e}", file=sys.stderr)
        return 2
    if not items:
        print(json.dumps({"outcome": "none_approved"}))
        return 0
    try:
        if args.push:
            why = refuse_reason(args.repo)
            if why:
                print(f"--push refused: {why}", file=sys.stderr)
                return 2
        outcomes = register_all(items, args)
    except GitError as e:
        print(e, file=sys.stderr)
        return 2

    # Publishing is repeated for a duplicate: an earlier run may have ended
    # before it started the publishing. It does nothing when all is published.
    if args.push and os.environ.get("GITHUB_OUTPUT") and any(
            o["status"] in ("registered", "duplicate") for o in outcomes.values()):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write("publish=true\n")
    failed = False
    for item in items:
        outcome = outcomes.get(item["key"])
        if outcome is None:
            continue
        summary = {"id": hashlib.sha256(item["key"].encode()).hexdigest()[:8],
                   "outcome": outcome["status"]}
        for k in ("event_id", "reason"):
            if outcome.get(k):
                summary[k] = outcome[k]
        if args.push:
            report(api, item["key"], outcome, summary)
        failed |= outcome["status"] in ("failed", "retry", "not_pushed") or "report" in summary
        print(json.dumps(summary, ensure_ascii=False), flush=True)
    if len(outcomes) < len(items):
        print(json.dumps({"left_for_the_next_run": len(items) - len(outcomes)}))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
