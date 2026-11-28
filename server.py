"""Job Agent MCP server - LinkedIn + Naukri, run locally by Claude Desktop / Claude Code.

Never print() here: stdout is the MCP channel. Logs go to stderr.
"""

import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mcp.server.fastmcp import FastMCP  # noqa: E402

from core import tracker  # noqa: E402
from core.browser import Browsers, NotLoggedIn  # noqa: E402
from core.config import load_config  # noqa: E402
from sites import linkedin, naukri  # noqa: E402

logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(asctime)s %(message)s")

INSTRUCTIONS = """
Job search assistant for LinkedIn and Naukri, running in the user's own browser.

Workflow:
1. get_my_profile once, so you know the user's resume and skills.
2. search_jobs (or tracker_list status='new' for jobs already scraped).
3. For promising jobs, get_job_details and score them 0-100 against the profile.
   Save every score with tracker_update (status 'shortlisted' if >= 75, else 'skipped').
4. Show the user the shortlist (title, company, score, one-line reason) and ask
   which ones to apply to.
5. Apply ONLY to jobs the user explicitly approved:
   - LinkedIn: linkedin_start_easy_apply -> answer gaps with linkedin_answer
     (ask the user, never invent answers) -> linkedin_next_step -> show the review
     -> linkedin_submit(confirm=True) after the user says yes.
   - Naukri: naukri_apply(confirm=True) submits immediately, so get approval first.
     If it returns a question, ask the user and call naukri_answer.
6. Respect the daily application limit. Never post to LinkedIn without showing
   the exact text and getting approval.
"""

mcp = FastMCP("job-agent", instructions=INSTRUCTIONS)
_b: Browsers | None = None


def b() -> Browsers:
    global _b
    if _b is None:
        _b = Browsers()
    return _b


def out(obj) -> str:
    return obj if isinstance(obj, str) else json.dumps(obj, indent=2, ensure_ascii=False)


def _limit_reached() -> str | None:
    cap = load_config()["limits"]["max_applications_per_day"]
    done = tracker.applied_today()
    return f"Daily limit reached ({done}/{cap} applications today). Stop for today." if done >= cap else None


def _guard(fn):
    """Turn NotLoggedIn into a readable message instead of a crash."""
    import functools

    @functools.wraps(fn)
    async def wrapper(*a, **kw):
        try:
            return await fn(*a, **kw)
        except NotLoggedIn as e:
            return str(e)
    return wrapper


# ---------------------------------------------------------------- setup
@mcp.tool()
@_guard
async def login(site: str) -> str:
    """Open LinkedIn or Naukri (site = 'linkedin' or 'naukri') in the user's normal
    Chrome so they can log in by hand (captchas work there). Tell the user to close
    that window once they see their feed/homepage. The login is saved and reused.
    If this tool times out, ask the user to run `python cli.py login <site>` instead."""
    mod = {"linkedin": linkedin, "naukri": naukri}.get(site.lower())
    if not mod:
        return "site must be 'linkedin' or 'naukri'"
    return await mod.login(b())


@mcp.tool()
async def get_my_profile() -> str:
    """The user's resume (markdown) and search preferences - use for scoring jobs."""
    cfg = load_config()
    p = Path(cfg["profile"]["resume_markdown"]).expanduser()
    resume = p.read_text(encoding="utf-8") if p.exists() else f"(No resume found at {p} - ask the user to add one.)"
    return out({"search_preferences": cfg["search"], "resume": resume})


# ---------------------------------------------------------------- search + details
@mcp.tool()
@_guard
async def search_jobs(site: str, keywords: str, location: str, posted_within_days: int | None = None,
                      experience_years: int | None = None, easy_apply_only: bool = False,
                      limit: int = 25, include_seen: bool = False) -> str:
    """Search jobs on 'linkedin' or 'naukri'. New jobs are saved to the tracker.
    By default only jobs not seen before are returned (include_seen=True for all).
    experience_years is used by Naukri; easy_apply_only by LinkedIn."""
    cfg = load_config()["search"]
    days = posted_within_days if posted_within_days is not None else cfg["posted_within_days"]
    if site.lower() == "linkedin":
        jobs = await linkedin.search_jobs(b(), keywords, location, days, easy_apply_only, limit)
    elif site.lower() == "naukri":
        exp = experience_years if experience_years is not None else cfg["experience_years"]
        jobs = await naukri.search_jobs(b(), keywords, location, exp, days, limit)
    else:
        return "site must be 'linkedin' or 'naukri'"
    fresh = [j for j in jobs if tracker.add_job(j)]
    shown = jobs if include_seen else fresh
    return out({"found": len(jobs), "new": len(fresh), "jobs": shown})


@mcp.tool()
@_guard
async def get_job_details(site: str, job_id: str) -> str:
    """Full description + how to apply ('easy_apply', 'naukri_apply', 'external',
    'already_applied'). Saves the description to the tracker."""
    site = site.lower()
    if site == "linkedin":
        d = await linkedin.job_details(b(), job_id)
    elif site == "naukri":
        row = tracker.get_job(site, job_id)
        if not row or not row.get("url"):
            return "Unknown Naukri job_id - run search_jobs first."
        d = await naukri.job_details(b(), row["url"])
    else:
        return "site must be 'linkedin' or 'naukri'"
    tracker.add_job({**d, "job_id": job_id})
    tracker.update_job(site, job_id, description=d.get("description"),
                       easy_apply=int(d.get("apply_type") in ("easy_apply", "naukri_apply")),
                       status="external" if d.get("apply_type") == "external" else None)
    return out(d)


# ---------------------------------------------------------------- tracker
@mcp.tool()
async def tracker_list(status: str | None = None, site: str | None = None, limit: int = 30) -> str:
    """List tracked jobs. status: new, shortlisted, skipped, applied, external,
    check_manually, failed. Sorted by score."""
    return out(tracker.list_jobs(status, site, limit))


@mcp.tool()
async def tracker_update(site: str, job_id: str, status: str | None = None,
                         score: int | None = None, notes: str | None = None) -> str:
    """Save your score (0-100), a status and a short reason for a job."""
    ok = tracker.update_job(site.lower(), job_id, status=status, score=score, notes=notes)
    return "Saved." if ok else "Job not found in tracker."


@mcp.tool()
async def tracker_stats() -> str:
    """Counts per site and status, plus applications sent today."""
    s = tracker.stats()
    s["daily_limit"] = load_config()["limits"]["max_applications_per_day"]
    s["csv_export"] = str(tracker.export_csv())
    return out(s)


# ---------------------------------------------------------------- LinkedIn apply
@mcp.tool()
@_guard
async def linkedin_start_easy_apply(job_id: str) -> str:
    """Open LinkedIn Easy Apply and auto-fill from answers.json. Does NOT submit.
    Returns filled fields and unanswered questions (ask the user about those)."""
    if msg := _limit_reached():
        return msg
    return out(await linkedin.start_easy_apply(b(), job_id))


@mcp.tool()
async def linkedin_answer(field_label: str, value: str) -> str:
    """Fill one field of the open Easy Apply form (match by part of its label)."""
    return await linkedin.answer(field_label, value)


@mcp.tool()
async def linkedin_next_step() -> str:
    """Go to the next Easy Apply step (Next / Review). Never submits."""
    return out(await linkedin.next_step())


@mcp.tool()
async def linkedin_submit(confirm: bool = False) -> str:
    """Submit the open Easy Apply application. confirm=True only after the user
    approved this specific application on the review step."""
    if not confirm:
        return "Not submitted. Show the review to the user and get a yes first."
    if msg := _limit_reached():
        return msg
    job = linkedin._apply_job
    r = await linkedin.submit()
    if job and r["status"] in ("applied", "check_manually"):
        tracker.update_job("linkedin", job, status=r["status"])
    return out(r)


@mcp.tool()
async def linkedin_cancel() -> str:
    """Close the open Easy Apply form without submitting."""
    return await linkedin.cancel_easy_apply()


# ---------------------------------------------------------------- Naukri apply
@mcp.tool()
@_guard
async def naukri_apply(job_id: str, confirm: bool = False) -> str:
    """Apply on Naukri. Clicking Apply submits immediately, so confirm=True only
    after the user approved this job. Recruiter questions are answered from
    answers.json; unknown ones come back as status 'question'."""
    if not confirm:
        return "Not applied. Naukri submits on click - get the user's approval first."
    if msg := _limit_reached():
        return msg
    row = tracker.get_job("naukri", job_id)
    if not row or not row.get("url"):
        return "Unknown Naukri job_id - run search_jobs first."
    r = await naukri.apply(b(), row["url"])
    _record_naukri(job_id, r)
    return out(r)


@mcp.tool()
async def naukri_answer(value: str) -> str:
    """Answer the current Naukri recruiter question (use the user's answer)."""
    job = naukri._apply_job
    r = await naukri.answer(value)
    if job:
        _record_naukri(job, r)
    return out(r)


def _record_naukri(job_id: str, r: dict):
    status = {"applied": "applied", "check_manually": "check_manually", "external": "external",
              "already_applied": "applied"}.get(r.get("status"))
    if status:
        tracker.update_job("naukri", job_id, status=status)


@mcp.tool()
@_guard
async def naukri_refresh_profile() -> str:
    """Re-save the Naukri profile without changing anything, so it shows as
    'updated today' to recruiters. Safe to run once a day."""
    cfg = load_config()["naukri"]
    return out(await naukri.refresh_profile(b(), cfg["refresh_method"], cfg["resume_path"]))


# ---------------------------------------------------------------- LinkedIn post
@mcp.tool()
@_guard
async def linkedin_create_post(text: str, confirm: bool = False) -> str:
    """Publish a LinkedIn post. It is public immediately: show the exact text and
    call with confirm=True only after the user approves."""
    if not confirm:
        return "Not posted. Show the text to the user and get approval first."
    return await linkedin.create_post(b(), text)


if __name__ == "__main__":
    mcp.run()
