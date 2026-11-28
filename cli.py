"""Command line for things that run without Claude.

  python cli.py login linkedin|naukri        save a login (once)
  python cli.py scrape [--site naukri]       scrape all roles x locations into the tracker + CSV
  python cli.py refresh-naukri [--jitter 45] daily Naukri profile refresh (for cron / Task Scheduler)
  python cli.py stats                         tracker summary
"""

import argparse
import asyncio
import json
import logging
import random
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from core import tracker  # noqa: E402
from core.browser import Browsers, NotLoggedIn  # noqa: E402
from core.config import DATA_DIR, load_config  # noqa: E402
from sites import linkedin, naukri  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
log = logging.getLogger("job-agent")


async def cmd_login(site: str):
    b = Browsers(headless=False)
    try:
        mod = linkedin if site == "linkedin" else naukri
        print(f"Opening {b.channel} - log in to {site}, wait until you see your feed/homepage,")
        print("then CLOSE that browser window. (Up to 10 minutes.)")
        print(await mod.login(b))
    finally:
        await b.close()


async def cmd_scrape(sites: list[str]):
    cfg = load_config()["search"]
    b = Browsers()
    total_new = 0
    try:
        for site in sites:
            for role in cfg["roles"]:
                for loc in cfg["locations"]:
                    try:
                        if site == "linkedin":
                            jobs = await linkedin.search_jobs(b, role, loc, cfg["posted_within_days"],
                                                              cfg["linkedin_easy_apply_only"],
                                                              cfg["max_results_per_search"])
                        else:
                            jobs = await naukri.search_jobs(b, role, loc, cfg["experience_years"],
                                                            cfg["posted_within_days"],
                                                            cfg["max_results_per_search"])
                    except NotLoggedIn as e:
                        print(e)
                        break
                    except Exception as e:  # keep going if one search breaks
                        log.warning("%s '%s' in %s failed: %s", site, role, loc, e)
                        continue
                    new = sum(tracker.add_job(j) for j in jobs)
                    total_new += new
                    print(f"[{site}] {role} | {loc}: {len(jobs)} found, {new} new")
    finally:
        await b.close()
    print(f"\nDone. {total_new} new jobs. CSV: {tracker.export_csv()}")
    print("Next: ask Claude to 'score my new jobs from the tracker'.")


async def cmd_refresh(jitter: int, headless: bool | None):
    if jitter > 0:
        wait = random.randint(0, jitter * 60)
        print(f"Waiting {wait // 60} min {wait % 60} s (random jitter)...")
        await asyncio.sleep(wait)
    cfg = load_config()["naukri"]
    b = Browsers(headless=headless)
    try:
        result = await naukri.refresh_profile(b, cfg["refresh_method"], cfg["resume_path"])
    except NotLoggedIn as e:
        result = {"ok": False, "reason": str(e)}
    finally:
        await b.close()
    line = f"{datetime.now():%Y-%m-%d %H:%M} {json.dumps(result)}"
    with open(DATA_DIR / "refresh.log", "a", encoding="utf-8") as f:
        f.write(line + "\n")
    print(line)
    sys.exit(0 if result.get("ok") else 1)


def main():
    ap = argparse.ArgumentParser(description="Job Agent CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("login")
    p.add_argument("site", choices=["linkedin", "naukri"])
    p = sub.add_parser("scrape")
    p.add_argument("--site", choices=["linkedin", "naukri"], help="only this site (default: both)")
    p = sub.add_parser("refresh-naukri")
    p.add_argument("--jitter", type=int, default=0, help="wait a random 0..N minutes first")
    p.add_argument("--headless", action="store_true", help="run without a visible window")
    sub.add_parser("stats")
    a = ap.parse_args()

    if a.cmd == "login":
        asyncio.run(cmd_login(a.site))
    elif a.cmd == "scrape":
        asyncio.run(cmd_scrape([a.site] if a.site else load_config()["search"]["sites"]))
    elif a.cmd == "refresh-naukri":
        asyncio.run(cmd_refresh(a.jitter, True if a.headless else None))
    elif a.cmd == "stats":
        print(json.dumps(tracker.stats(), indent=2))


if __name__ == "__main__":
    main()
