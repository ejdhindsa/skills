#!/usr/bin/env python3
"""Builds the test plan page from a plan JSON file, and records runs of the plan.

usage: build-plan.py <plan.json> <plan.html> [--theme <theme.css>]
       build-plan.py --add-run <results.json> <plan.json> [--by <text>]

Build: validates the plan and writes the page. It also reads every runs/*.json next to plan.json
and puts the latest run's results, its verdict and a line per earlier run on the page.
Theme: --theme, else $CREATE_TEST_PLAN_HOME/theme.css (default home ~/.claude/create-test-plan),
else theme-blackfox.css next to this script. A theme defines the CSS tokens on :root that
theme-blackfox.css defines; it may start with an @import of Google Fonts.

--add-run: checks a results file from the ctp-runner agent against the plan, stamps each result
with the step's current revision and saves it as runs/<id>.json next to plan.json. With rerunOf
set, it replaces those steps' results in that run instead. It prints every problem and saves
nothing while any result is invalid. --by overrides the file's "by" on a new run.

plan.json schema (fields ending in Html are HTML; everything else is plain text):
{
  "meta": {
    "id": "proj-123",                       # keys the viewer's saved results; keep it on updates
    "title": "Order Export Test Plan",      # <title>: a 2-4 word name
    "summaryHtml": "...",                   # what the plan proves and where it runs, one paragraph
    "ticket": {"key": "PROJ-123", "summary": "...", "url": "https://..."},   # optional; key null for a pasted ticket
    "repos": [{"name": "orders-api", "branch": "...", "base": "develop",
               "mergeBase": "6c1a2b3", "head": "63a5c79", "uncommitted": false}],
    "env": "...",                           # services, databases and ports the plan uses; goes into the prompts
    "agentNotes": "...",                    # optional: how an agent runs REPL or other interactive steps headless
    "terminals": [{"id": "T1", "what": "API node REPL"}],
    "time": "about 40 minutes",
    "dryRun": null,                         # legacy; older plans only. Runs live in runs/
    "updated": "2026-11-27",
    "url": "https://claude.ai/..."          # set after the first publish
  },
  "checkFirst": [{"kind": "gap|warn", "html": "..."}],
  "notes": [{"title": "Two nodes.", "html": "...", "kind": "bad"}],          # kind optional
  "fields": [{"id": "sidA", "label": "Event sid A", "default": "+30d", "hint": "...", "from": "A1"}],
  "coverage": [{"item": "ticket scope item", "steps": ["a1"], "status": "covered|partial|untested", "note": "..."}],
  "parts": [{"id": "a", "kind": "auto|setup|test|regression|cleanup", "title": "A. Export an order",
             "needsHtml": "...", "resetNotNeeded": "reason"}],
  "steps": [{"id": "a1", "part": "a", "num": "A1", "title": "...", "why": "...",
             "cmds": [{"term": "T1 REPL", "text": "..."}], "do": ["..."], "expect": ["..."],
             "covers": [{"repo": "orders-api", "file": "src/orders/export.js", "symbol": "exportOrder"}],
             "causes": ["..."], "reset": true}],
  "troubleshooting": [{"seeHtml": "...", "causeHtml": "...", "fixHtml": "..."}],
  "dryRunFindings": [{"whatHtml": "...", "whereHtml": "...", "impactHtml": "..."}]   # code problems runs found
}

{{fieldId}} in why, cmds, do and expect is replaced with the viewer's value for that field.
A field default of "+30d" or "-2d" means that many days from the day the page is opened.

Results file (ctp-runner writes it; --add-run adds id and rev):
{
  "plan": "proj-123",                       # meta.id
  "scope": "full|read-only|rerun",
  "rerunOf": "20261130-141200",             # rerun only: the id of the run to update
  "by": "ctp-runner (Claude Haiku 5.5, effort high)",
  "date": "2026-11-30",
  "heads": {"orders-api": "63a5c79"},       # git HEAD of each repo when the run started
  "leftovers": ["..."],                     # processes, containers or rows the run could not remove
  "results": [{"step": "A1",                # step num or id
               "result": "pass|fail|skip|blocked",
               "evidence": [{"expect": 0, "saw": "the exact log line or value", "match": true}],
               "saw": "...",                # fail, skip, blocked: what happened, or why it did not run
               "ran": [{"term": "T1", "text": "..."}],   # only commands that differed from the step's
               "triage": "code|plan|env",   # failed steps; set by /create-test-plan, not the runner
               "note": "..."}]              # set by /create-test-plan
}
A pass needs evidence with match true for every expect line of the step (index from 0).
"""
import datetime, glob, hashlib, html, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
PART_KINDS = {"auto", "setup", "test", "regression", "cleanup"}
STATUSES = {"covered", "partial", "untested"}
RESULTS = ("pass", "fail", "skip", "blocked")
TRIAGE = ("code", "plan", "env")
SCOPES = ("full", "read-only", "rerun")
PLACEHOLDER = re.compile(r"\{\{(\w+)\}\}")


def load_json(path, what):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError) as e:
        sys.exit(f"cannot read {what} {path}: {e}")


def write_json(path, data):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def check_plan(plan):
    """Validates the plan and sets each step's rev. Returns (errors, warnings)."""
    errors, warnings = [], []
    err, warn = errors.append, warnings.append

    meta = plan.get("meta") or {}
    for key in ("id", "title", "summaryHtml", "env"):
        if not meta.get(key):
            err(f"meta.{key} is required")
    repos = meta.get("repos") or []
    if not repos:
        err("meta.repos needs at least one repo")
    for i, r in enumerate(repos):
        for key in ("name", "branch", "base", "mergeBase", "head"):
            if not r.get(key):
                err(f"meta.repos[{i}].{key} is required")

    fields = plan.get("fields") or []
    field_ids = set()
    for i, f in enumerate(fields):
        if not f.get("id") or not f.get("label"):
            err(f"fields[{i}] needs id and label")
        elif f["id"] in field_ids:
            err(f"fields: duplicate id {f['id']}")
        field_ids.add(f.get("id"))

    parts = plan.get("parts") or []
    part_ids = {}
    for i, p in enumerate(parts):
        pid = p.get("id")
        if not pid or not p.get("title"):
            err(f"parts[{i}] needs id and title")
            continue
        if pid in part_ids:
            err(f"parts: duplicate id {pid}")
        if p.get("kind") not in PART_KINDS:
            err(f"part {pid}: kind must be one of {sorted(PART_KINDS)}")
        part_ids[pid] = p
    kinds = [p.get("kind") for p in parts]
    if kinds.count("auto") != 1:
        err("plan needs exactly one part of kind auto (step 0: automated checks)")
    if "test" not in kinds:
        err("plan needs at least one part of kind test")
    if "regression" not in kinds:
        err("plan needs a part of kind regression (regression and rollout checks)")
    if "cleanup" not in kinds:
        err("plan needs a part of kind cleanup")

    def check_text(where, text):
        for name in PLACEHOLDER.findall(text or ""):
            if name not in field_ids:
                err(f"{where}: {{{{{name}}}}} is not a field id")

    steps = plan.get("steps") or []
    step_ids, step_refs = set(), set()
    for i, s in enumerate(steps):
        sid = s.get("id") or f"#{i}"
        if not s.get("id"):
            err(f"steps[{i}] needs an id")
        elif s["id"] in step_ids:
            err(f"steps: duplicate id {s['id']}")
        step_ids.add(sid)
        own = {str(x).lower() for x in (s.get("id"), s.get("num")) if x}
        for ref in sorted(own & step_refs):
            err(f"step {sid}: id or num {ref!r} is used by another step")
        step_refs |= own
        if s.get("part") not in part_ids:
            err(f"step {sid}: part {s.get('part')!r} does not exist")
        for key in ("title", "why"):
            if not s.get(key):
                err(f"step {sid}: {key} is required")
        cmds, todo, expect = s.get("cmds") or [], s.get("do") or [], s.get("expect") or []
        if not cmds and not todo:
            err(f"step {sid}: needs cmds or do")
        if not expect or not all(isinstance(x, str) and x.strip() for x in expect):
            err(f"step {sid}: expect needs at least one non-empty line")
        for j, c in enumerate(cmds):
            if not c.get("term") or not c.get("text"):
                err(f"step {sid}: cmds[{j}] needs term and text")
            check_text(f"step {sid} cmds[{j}]", c.get("text"))
        for j, t in enumerate(todo):
            check_text(f"step {sid} do[{j}]", t)
        for j, t in enumerate(expect):
            check_text(f"step {sid} expect[{j}]", t)
        check_text(f"step {sid} why", s.get("why"))
        for j, c in enumerate(s.get("covers") or []):
            if not c.get("file"):
                err(f"step {sid}: covers[{j}] needs file")
        kind = part_ids.get(s.get("part"), {}).get("kind")
        if kind in ("test", "regression") and not s.get("reset") and not s.get("covers"):
            warn(f"step {sid}: no covers, so the fix prompt can't point at the code it exercises")
        s["rev"] = hashlib.sha1(json.dumps([cmds, todo, expect], sort_keys=True).encode()).hexdigest()[:10]

    terminal_ids = [t.get("id") for t in meta.get("terminals") or [] if t.get("id")]
    for s in steps:
        for c in s.get("cmds") or []:
            term = c.get("term") or ""
            if term and not any(term == t or term.startswith(t + " ") for t in terminal_ids):
                warn(f"step {s.get('id')}: terminal {term!r} is not declared in meta.terminals")

    for pid, p in part_ids.items():
        own = [s for s in steps if s.get("part") == pid]
        if not own:
            err(f"part {pid}: has no steps")
        if p.get("kind") in ("test", "regression") and not any(s.get("reset") for s in own) and not p.get("resetNotNeeded"):
            err(f"part {pid}: needs a step with reset: true, or resetNotNeeded with the reason")

    for f in fields:
        if f.get("from") and str(f["from"]).lower() not in step_refs:
            warn(f"field {f.get('id')}: from {f['from']!r} matches no step id or num")

    for i, c in enumerate(plan.get("coverage") or []):
        if not c.get("item"):
            err(f"coverage[{i}] needs item")
        if c.get("status") not in STATUSES:
            err(f"coverage[{i}]: status must be one of {sorted(STATUSES)}")
        for ref in c.get("steps") or []:
            if ref not in step_ids:
                err(f"coverage[{i}]: step {ref!r} does not exist")
        if c.get("status") == "covered" and not c.get("steps"):
            err(f"coverage[{i}]: covered but lists no steps")

    for i, c in enumerate(plan.get("checkFirst") or []):
        if c.get("kind") not in ("gap", "warn") or not c.get("html"):
            err(f"checkFirst[{i}] needs kind gap|warn and html")

    if not plan.get("troubleshooting"):
        err("troubleshooting needs at least one row")
    for i, t in enumerate(plan.get("troubleshooting") or []):
        for key in ("seeHtml", "causeHtml", "fixHtml"):
            if not t.get(key):
                err(f"troubleshooting[{i}].{key} is required")

    return errors, warnings


def step_refs(plan):
    refs = {}
    for s in plan.get("steps") or []:
        for ref in (s.get("id"), s.get("num")):
            if ref:
                refs[str(ref).lower()] = s
    return refs


def check_results(run, plan, err, warn, adding):
    """Returns [(result, step)] for the valid results, with result["step"] set to the step id.

    adding: the file comes from the runner, so every pass must carry matching evidence and an
    unknown step is an error. A saved run is only checked for shape, and results for steps the
    plan no longer has are dropped with a warning.
    """
    refs = step_refs(plan)
    results = run.get("results")
    if not isinstance(results, list):
        err("results must be a list")
        return []
    seen, out = set(), []
    for i, r in enumerate(results):
        if not isinstance(r, dict):
            err(f"results[{i}] must be an object")
            continue
        ref = str(r.get("step") or "").strip()
        s = refs.get(ref.lower())
        if not s:
            if adding:
                err(f"results[{i}]: step {ref!r} is not in the plan")
            else:
                warn(f"results[{i}]: step {ref!r} is no longer in the plan; ignored")
            continue
        where = f"step {s.get('num') or s['id']}"
        if s["id"] in seen:
            err(f"{where}: more than one result")
            continue
        seen.add(s["id"])
        v = r.get("result")
        if v not in RESULTS:
            err(f"{where}: result must be one of {', '.join(RESULTS)}")
            continue
        n = len(s.get("expect") or [])
        evidence = r.get("evidence") or []
        if not isinstance(evidence, list):
            err(f"{where}: evidence must be a list")
            evidence = []
        matched = {}
        for j, e in enumerate(evidence):
            if not isinstance(e, dict) or type(e.get("expect")) is not int or not 0 <= e["expect"] < n:
                err(f"{where}: evidence[{j}].expect must be an index from 0 to {n - 1}")
            elif not str(e.get("saw") or "").strip():
                err(f"{where}: evidence[{j}] needs saw")
            elif not isinstance(e.get("match"), bool):
                err(f"{where}: evidence[{j}].match must be true or false")
            else:
                matched[e["expect"]] = matched.get(e["expect"], True) and e["match"]
        if adding and v == "pass":
            missing = [str(k) for k in range(n) if k not in matched]
            wrong = [str(k) for k, ok in sorted(matched.items()) if not ok]
            if missing:
                err(f"{where}: pass without evidence for expect line {', '.join(missing)}")
            if wrong:
                err(f"{where}: pass, but the evidence for expect line {', '.join(wrong)} does not match")
        failed_line = any(not ok for ok in matched.values())
        if v != "pass" and not str(r.get("saw") or "").strip() and not (v == "fail" and failed_line):
            err(f"{where}: {v} needs saw: what happened, or why the step did not run")
        ran = r.get("ran") or []
        if not isinstance(ran, list) or not all(isinstance(c, dict) and c.get("term") and c.get("text") for c in ran):
            err(f"{where}: ran must be a list of {{term, text}}")
        t = r.get("triage")
        if t is not None and t not in TRIAGE:
            err(f"{where}: triage must be one of {', '.join(TRIAGE)}")
        elif t is not None and v != "fail":
            err(f"{where}: triage applies to failed steps only")
        out.append((dict(r, step=s["id"]), s))
    order = {s["id"]: i for i, s in enumerate(plan.get("steps") or [])}
    out.sort(key=lambda pair: order[pair[1]["id"]])
    return out


def summarize(plan, run, current=True):
    """Verdict and counts for one run. current: results from an older step revision count as stale."""
    parts = {p.get("id"): p for p in plan.get("parts") or []}
    steps = plan.get("steps") or []
    by_step = {r["step"]: r for r in run.get("results") or []}
    state = {}
    for s in steps:
        r = by_step.get(s["id"])
        state[s["id"]] = "not run" if not r else "stale" if current and r.get("rev") != s.get("rev") else r["result"]

    def verdict(ids):
        if not ids:
            return "incomplete"
        code_fail = any(state[i] == "fail" and by_step[i].get("triage") not in ("plan", "env") for i in ids)
        if code_fail:
            return "fail"
        return "pass" if all(state[i] == "pass" for i in ids) else "incomplete"

    def counts(ids):
        c = {k: 0 for k in RESULTS + ("stale", "not run")}
        for i in ids:
            c[state[i]] += 1
        c["total"] = len(ids)
        return c

    counted = [s["id"] for s in steps if parts.get(s.get("part"), {}).get("kind") != "cleanup"]
    part_rows = []
    for p in plan.get("parts") or []:
        if p.get("kind") == "cleanup":
            continue
        ids = [s["id"] for s in steps if s.get("part") == p.get("id")]
        part_rows.append({"part": p.get("id"), "verdict": verdict(ids), "counts": counts(ids)})
    coverage = []
    for c in plan.get("coverage") or []:
        ids = [i for i in c.get("steps") or [] if i in state]
        v = verdict(ids) if ids else None
        coverage.append({"item": c.get("item"), "steps": ids,
                         "result": {"pass": "verified", "fail": "failed", "incomplete": "not verified", None: "untested"}[v]})
    return {"verdict": verdict(counted), "counts": counts(counted), "parts": part_rows,
            "coverage": coverage, "state": state}


def counts_line(c):
    shown = [f"{c[k]} {k}" for k in RESULTS + ("stale", "not run") if c[k]]
    return f"{c['total']} step{'' if c['total'] == 1 else 's'}: " + (", ".join(shown) or "none recorded")


def add_run(src, plan_path, by):
    plan = load_json(plan_path, "plan")
    errors, _ = check_plan(plan)
    if errors:
        for e in errors:
            print("error: plan:", e, file=sys.stderr)
        sys.exit("fix the plan and rebuild it before adding a run")
    run = load_json(src, "results file")
    errors, warnings = [], []
    err, warn = errors.append, warnings.append
    meta = plan["meta"]
    if run.get("plan") != meta["id"]:
        err(f"plan is {run.get('plan')!r}, but this plan's meta.id is {meta['id']!r}")
    scope, parent = run.get("scope"), run.get("rerunOf")
    if scope not in SCOPES:
        err(f"scope must be one of {', '.join(SCOPES)}")
    if (scope == "rerun") != bool(parent):
        err("a rerun needs rerunOf, and only a rerun has it")
    heads = run.get("heads") or {}
    repo_names = {r["name"] for r in meta["repos"]}
    if not isinstance(heads, dict):
        err("heads must map repo name to commit")
        heads = {}
    for name in repo_names - set(heads):
        warn(f"heads has no commit for {name}")
    leftovers = run.get("leftovers") or []
    if not isinstance(leftovers, list) or not all(isinstance(x, str) for x in leftovers):
        err("leftovers must be a list of strings")
        leftovers = []
    checked = check_results(run, plan, err, warn, adding=True)
    for w in warnings:
        print("warning:", w, file=sys.stderr)
    if errors:
        for e in errors:
            print("error:", e, file=sys.stderr)
        sys.exit(f"{len(errors)} problems; nothing saved")

    for r, s in checked:
        r["rev"] = s["rev"]
    today = datetime.date.today().isoformat()
    runs_dir = os.path.join(os.path.dirname(os.path.abspath(plan_path)), "runs")
    os.makedirs(runs_dir, exist_ok=True)
    if parent:
        path = os.path.join(runs_dir, f"{parent}.json")
        if not os.path.isfile(path):
            sys.exit(f"rerunOf: no run {parent} in {runs_dir}")
        record = load_json(path, "run")
        for name, head in heads.items():
            old = str((record.get("heads") or {}).get(name) or "")
            if old and not (old.startswith(head) or head.startswith(old)):
                print(f"warning: {name} moved from {old} to {head} between the run and the rerun", file=sys.stderr)
        new = {r["step"]: dict(r, rerun=run.get("date") or today) for r, _ in checked}
        merged = [x for x in record.get("results") or [] if x.get("step") not in new] + list(new.values())
        order = {s["id"]: i for i, s in enumerate(plan["steps"])}
        record["results"] = sorted(merged, key=lambda x: order.get(x.get("step"), len(order)))
        record["leftovers"] = (record.get("leftovers") or []) + leftovers
    else:
        run_id = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        path = os.path.join(runs_dir, f"{run_id}.json")
        record = {"id": run_id, "plan": meta["id"], "scope": scope, "by": by or run.get("by") or "ctp-runner",
                  "date": run.get("date") or today, "heads": heads, "leftovers": leftovers,
                  "results": [r for r, _ in checked]}
    write_json(path, record)

    summary = summarize(plan, record)
    print(f"saved {path}")
    print(f"run {record['id']}: {summary['verdict']}, {counts_line(summary['counts'])}")
    by_step = {r["step"]: r for r in record["results"]}
    for s in plan["steps"]:
        r = by_step.get(s["id"])
        if not r:
            continue
        label = s.get("num") or s["id"]
        if r["result"] != "pass":
            print(f"  {label} {r['result']}: {r.get('saw') or 'see evidence'}" + (f" [triage: {r['triage']}]" if r.get("triage") else ""))
        if r.get("ran"):
            print(f"  {label} ran different commands; check them against the step")
    for x in record.get("leftovers") or []:
        print(f"  left behind: {x}")


def build(src, out, theme_path):
    plan = load_json(src, "plan")
    errors, warnings = check_plan(plan)
    err, warn = errors.append, warnings.append
    meta = plan.get("meta") or {}
    steps = {s.get("id"): s for s in plan.get("steps") or []}

    runs = []
    for path in sorted(glob.glob(os.path.join(os.path.dirname(os.path.abspath(src)), "runs", "*.json"))):
        name = os.path.basename(path)
        run = load_json(path, "run")
        if run.get("plan") != meta.get("id"):
            warn(f"{name}: plan {run.get('plan')!r} is not this plan; ignored")
            continue
        checked = check_results(run, plan, lambda e: err(f"{name}: {e}"), lambda w: warn(f"{name}: {w}"), adding=False)
        run["results"] = [r for r, _ in checked]
        runs.append(run)
    runs.sort(key=lambda r: str(r.get("id")))

    if runs and not errors:
        latest = runs[-1]
        for r in latest["results"]:
            s = steps[r["step"]]
            label = s.get("num") or s["id"]
            r["stale"] = r.get("rev") != s["rev"]
            if r["result"] == "fail" and not r.get("triage"):
                warn(f"latest run: {label} failed and has no triage")
            if r["result"] == "fail" and r.get("triage") == "plan" and not r["stale"]:
                warn(f"latest run: {label} is triaged as a plan error, but the step has not changed since the run")
        summary = summarize(plan, latest)
        summary.pop("state")
        plan["run"] = dict(summary, id=latest.get("id"), date=latest.get("date"), scope=latest.get("scope"),
                           by=latest.get("by"), heads=latest.get("heads") or {},
                           leftovers=latest.get("leftovers") or [],
                           results={r["step"]: r for r in latest["results"]})
        plan["runHistory"] = []
        for r in reversed(runs[:-1]):
            old = summarize(plan, r, current=False)
            plan["runHistory"].append({"id": r.get("id"), "date": r.get("date"), "scope": r.get("scope"),
                                       "by": r.get("by"), "heads": r.get("heads") or {},
                                       "verdict": old["verdict"], "counts": old["counts"]})

    for w in warnings:
        print("warning:", w, file=sys.stderr)
    if errors:
        for e in errors:
            print("error:", e, file=sys.stderr)
        sys.exit(1)

    if not theme_path:
        home = os.environ.get("CREATE_TEST_PLAN_HOME") or os.path.expanduser("~/.claude/create-test-plan")
        user_theme = os.path.join(home, "theme.css")
        theme_path = user_theme if os.path.isfile(user_theme) else os.path.join(HERE, "theme-blackfox.css")
    with open(theme_path, encoding="utf-8") as fh:
        theme = fh.read().replace("</", "<\\/")
    with open(os.path.join(HERE, "template.html"), encoding="utf-8") as fh:
        page = fh.read()

    data = json.dumps(plan, ensure_ascii=False).replace("<", "\\u003c")
    for token, value in (("__TITLE__", html.escape(meta["title"])), ("/*__THEME__*/", theme), ("__DATA__", data)):
        if page.count(token) != 1:
            sys.exit(f"template.html must contain {token} exactly once")
        page = page.replace(token, value)

    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(page)
    run_note = f", latest run {plan['run']['id']}: {plan['run']['verdict']}" if plan.get("run") else ", no runs"
    print(f"wrote {out}: {len(plan.get('parts') or [])} parts, {len(steps)} steps, {len(warnings)} warnings{run_note}, theme {theme_path}")


def take(args, flag):
    if flag not in args:
        return None
    i = args.index(flag)
    if i + 1 >= len(args):
        sys.exit(f"{flag} needs a value")
    value = args[i + 1]
    del args[i:i + 2]
    return value


def main():
    args = sys.argv[1:]
    theme_path, results, by = take(args, "--theme"), take(args, "--add-run"), take(args, "--by")
    if results:
        if len(args) != 1 or theme_path:
            sys.exit("usage: build-plan.py --add-run <results.json> <plan.json> [--by <text>]")
        add_run(results, args[0], by)
    elif len(args) == 2 and not by:
        build(args[0], args[1], theme_path)
    else:
        sys.exit(__doc__.split("\n\n")[1])


if __name__ == "__main__":
    main()
