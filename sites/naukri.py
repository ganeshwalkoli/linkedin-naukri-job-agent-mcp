"""Naukri: login, job search, job details, apply (with recruiter questions),
daily profile refresh."""

import re
from urllib.parse import quote, urlencode

from playwright.async_api import Page

from core.answers import find_answer
from core.browser import Browsers, NotLoggedIn, first_text, save_debug, wait_for_login

SITE = "naukri"
BASE = "https://www.naukri.com"
_DRAWERS = (".chatbot_Drawer", "[class*='chatbot_Drawer']")
DRAWER = ", ".join(_DRAWERS)


def in_drawer(*subs: str) -> str:
    """CSS for elements inside the chatbot drawer (handles the comma in DRAWER)."""
    return ", ".join(f"{d} {s}" for d in _DRAWERS for s in subs)
CHIPS = in_drawer(".chatbot_Chip", "[class*='chatbot_Chip']", ".ssrc__radio-btn-container label")
SUCCESS = re.compile(r"successfully applied|you have applied|applied successfully|application (has been )?(sent|submitted)", re.I)
SKIP = re.compile(r"^\s*skip", re.I)

_apply_page: Page | None = None
_apply_job: str | None = None


def _logged_out(url: str) -> bool:
    return "nlogin" in url or "/login" in url


def _logged_in(url: str) -> bool:
    return "/mnjuser/" in url and not _logged_out(url)


def job_id_from_url(url: str) -> str | None:
    m = re.search(r"-(\d{9,})(?:[/?#]|$)", url or "")
    return m.group(1) if m else None


# ---------------------------------------------------------------- login
async def _check_login(b: Browsers) -> bool:
    page = await b.new_page(SITE)
    try:
        await page.goto(f"{BASE}/mnjuser/profile", wait_until="domcontentloaded")
        await page.wait_for_timeout(3000)
        return _logged_in(page.url)
    finally:
        await page.close()


async def login(b: Browsers, wait_seconds: int = 600) -> str:
    """Log in by hand in your normal browser (no automation, so captchas work).
    The user closes that window after logging in; then the login is verified."""
    if await _check_login(b):
        return "Already logged in to Naukri."
    if await b.manual_login(SITE, f"{BASE}/nlogin/login", wait_seconds):
        return "Naukri login saved." if await _check_login(b) else \
            "Still not logged in to Naukri. Run login again and close the window only after you see your feed/homepage."
    # no Chrome/Edge installed - fall back to the automated browser
    page = await b.new_page(SITE)
    try:
        await page.goto(f"{BASE}/nlogin/login")
        ok = await wait_for_login(page, _logged_in, wait_seconds)
        return "Naukri login saved." if ok else "Timed out waiting for Naukri login. Try again."
    finally:
        await page.close()


# ---------------------------------------------------------------- search
def _search_url(keywords: str, location: str, page_no: int, experience: int | None, job_age: int | None) -> str:
    slug_k = re.sub(r"[^a-z0-9]+", "-", keywords.lower()).strip("-")
    slug_l = re.sub(r"[^a-z0-9]+", "-", location.lower()).strip("-")
    path = f"{slug_k}-jobs-in-{slug_l}" + (f"-{page_no}" if page_no > 1 else "")
    params = {"k": keywords, "l": location}
    if experience is not None:
        params["experience"] = experience
    if job_age:
        params["jobAge"] = job_age
    return f"{BASE}/{path}?{urlencode(params, quote_via=quote)}"


async def search_jobs(b: Browsers, keywords: str, location: str, experience: int | None = None,
                      posted_within_days: int | None = None, limit: int = 25) -> list[dict]:
    page = await b.new_page(SITE)
    jobs, seen = [], set()
    try:
        for page_no in range(1, 11):
            if len(jobs) >= limit:
                break
            await b.goto(page, SITE, _search_url(keywords, location, page_no, experience, posted_within_days))
            await page.mouse.wheel(0, 3000)
            await page.wait_for_timeout(1500)
            cards = None
            for sel in ("div.srp-jobtuple-wrapper", "div.cust-job-tuple", "article.jobTuple"):
                loc = page.locator(sel)
                if await loc.count():
                    cards = loc
                    break
            if cards is None:
                if page_no == 1:
                    await save_debug(page, "naukri_search")
                break
            n = await cards.count()
            for i in range(n):
                card = cards.nth(i)
                link_el = card.locator("a.title").first
                url = await link_el.get_attribute("href") if await link_el.count() else None
                jid = await card.get_attribute("data-job-id") or job_id_from_url(url)
                if not jid or jid in seen:
                    continue
                seen.add(jid)
                jobs.append({
                    "site": SITE,
                    "job_id": jid,
                    "title": await first_text(card, ["a.title"]),
                    "company": await first_text(card, ["a.comp-name", ".comp-name"]),
                    "location": await first_text(card, [".locWdth", ".loc-wrap", ".loc"]),
                    "experience": await first_text(card, [".expwdth", ".exp-wrap", ".exp"]),
                    "posted": await first_text(card, [".job-post-day"]),
                    "easy_apply": None,   # known only on the job page
                    "url": url,
                })
                if len(jobs) >= limit:
                    break
            if n < 20:
                break
    finally:
        await page.close()
    return jobs


# ---------------------------------------------------------------- details
async def _apply_type(page: Page) -> str:
    if await page.locator("#already-applied, button:has-text('Applied')").count():
        return "already_applied"
    if await page.locator("#company-site-button, button:has-text('Apply on company site')").count():
        return "external"
    if await page.locator("#apply-button, button.apply-button").count():
        return "naukri_apply"
    return "closed_or_unknown"


async def job_details(b: Browsers, url: str) -> dict:
    page = await b.new_page(SITE)
    try:
        await b.goto(page, SITE, url)
        return {
            "site": SITE, "job_id": job_id_from_url(page.url) or job_id_from_url(url), "url": url,
            "title": await first_text(page, ["h1"]),
            "company": await first_text(page, ["[class*='jd-header-comp-name'] a", "[class*='comp-name'] a"]),
            "experience": await first_text(page, ["[class*='exp'] span"]),
            "salary": await first_text(page, ["[class*='salary'] span"]),
            "location": await first_text(page, ["[class*='location'] a", "[class*='loc'] a"]),
            "apply_type": await _apply_type(page),
            "description": (await first_text(page, ["section[class*='job-desc']", "div[class*='dang-inner-html']",
                                                    ".job-desc"], first_line=False))[:8000],
        }
    finally:
        await page.close()


# ---------------------------------------------------------------- apply
async def _bot_question(p: Page) -> tuple[str, list[str]]:
    """Current recruiter question and its real answer choices.
    'Skip this question' chips are not answers, so they are left out - a question
    that only offers Skip is a free-text question (CTC, notice period...)."""
    msgs = p.locator(in_drawer(".botMsg", "[class*='botMsg']"))
    q = (await msgs.last.inner_text()).strip() if await msgs.count() else ""
    chips = p.locator(CHIPS)
    options: list[str] = []
    for t in await chips.all_inner_texts():
        t = t.strip()
        if t and not SKIP.match(t) and t not in options:
            options.append(t)
    return q, options


async def _verify_applied(p: Page) -> bool:
    """Naukri's confirmation text varies, so check the job page itself:
    after a successful apply the Apply button turns into 'Applied'."""
    try:
        await p.reload(wait_until="domcontentloaded")
        await p.wait_for_timeout(3000)
        return await _apply_type(p) == "already_applied"
    except Exception:
        return False


async def _send_answer(p: Page, value: str) -> bool:
    before, _ = await _bot_question(p)
    chips = p.locator(CHIPS)
    for i in range(await chips.count()):
        chip = chips.nth(i)
        if (await chip.inner_text()).strip().lower() == value.lower():
            await chip.click()
            await p.wait_for_timeout(1200)
            break
    else:
        box = p.locator(in_drawer("[contenteditable='true']", "textarea", "input[type='text']")).first
        if not await box.count():
            return False
        await box.click()
        await p.keyboard.type(value, delay=40)
        await p.wait_for_timeout(500)
    # some chips submit on click; only press send/save if still on the same question
    if await p.locator(DRAWER).count():
        after, _ = await _bot_question(p)
        if after == before:
            send = p.locator(in_drawer(".sendMsg", "[class*='sendMsg']", "button:has-text('Save')")).first
            if await send.count():
                await send.click()
    await p.wait_for_timeout(2500)
    return True


async def _continue() -> dict:
    """Answer recruiter questions from answers.json until done or stuck."""
    global _apply_page, _apply_job
    p, job = _apply_page, _apply_job
    asked: list[str] = []
    for _ in range(20):
        if await p.get_by_text(SUCCESS).count():
            await close_apply()
            return {"status": "applied", "job_id": job, "answered": asked}
        if not await p.locator(DRAWER).count():
            await p.wait_for_timeout(2000)
            ok = await p.get_by_text(SUCCESS).count() or await _verify_applied(p)
            await close_apply()
            if ok:
                return {"status": "applied", "job_id": job, "answered": asked}
            return {"status": "check_manually", "job_id": job, "answered": asked,
                    "message": "The job page does not show 'Applied'. Check Naukri > Applies."}
        q, options = await _bot_question(p)
        if asked and asked[-1].startswith(q + " -> "):
            return {"status": "question", "job_id": job, "question": q, "options": options,
                    "answered": asked, "message": "The saved answer was not accepted - ask the user."}
        val = find_answer(q)
        if options and val is not None and not any(o.lower() == val.lower() for o in options):
            val = None
        if val is None:
            return {"status": "question", "job_id": job, "question": q, "options": options,
                    "answered": asked,
                    "message": "Ask the user, then call naukri_answer with their answer."}
        if not await _send_answer(p, val):
            return {"status": "question", "job_id": job, "question": q, "options": options,
                    "answered": asked, "message": "Could not type the answer automatically."}
        asked.append(f"{q} -> {val}")
    return {"status": "check_manually", "job_id": job, "answered": asked,
            "message": "Too many questions - finish this one by hand."}


async def apply(b: Browsers, url: str) -> dict:
    """Click Apply. On Naukri this submits immediately unless the recruiter
    asks questions, so only call after the user approved this job."""
    global _apply_page, _apply_job
    await close_apply()
    _apply_page = await b.new_page(SITE)
    _apply_job = job_id_from_url(url)
    await b.goto(_apply_page, SITE, url)
    kind = await _apply_type(_apply_page)
    if kind != "naukri_apply":
        await close_apply()
        return {"status": kind, "job_id": _apply_job or job_id_from_url(url), "url": url}
    if _logged_out(_apply_page.url):
        raise NotLoggedIn(SITE)
    await _apply_page.locator("#apply-button, button.apply-button").first.click()
    await _apply_page.wait_for_timeout(4000)
    if _logged_out(_apply_page.url):
        raise NotLoggedIn(SITE)
    return await _continue()


async def answer(value: str) -> dict:
    if not _apply_page:
        return {"status": "error", "message": "No Naukri application in progress."}
    if not await _send_answer(_apply_page, value):
        return {"status": "error", "message": "Could not find where to type the answer."}
    return await _continue()


async def close_apply() -> str:
    global _apply_page, _apply_job
    if _apply_page:
        try:
            await _apply_page.close()
        except Exception:
            pass
    _apply_page, _apply_job = None, None
    return "Closed."


# ---------------------------------------------------------------- daily profile refresh
async def refresh_profile(b: Browsers, method: str = "headline", resume_path: str = "") -> dict:
    """Re-save the profile WITHOUT changing it, so Naukri marks it 'updated today'
    (recruiter search ranks recently-updated profiles higher).

    method="headline": open Resume headline, save the exact same text.
    method="resume":   re-upload the same resume file.
    """
    page = await b.new_page(SITE)
    try:
        await b.goto(page, SITE, f"{BASE}/mnjuser/profile")
        if not _logged_in(page.url):
            raise NotLoggedIn(SITE)

        if method == "resume":
            if not resume_path:
                return {"ok": False, "reason": "naukri.resume_path is not set in config.yaml"}
            upload = page.locator("input#attachCV, input[type='file']").first
            await upload.set_input_files(resume_path)
            await page.wait_for_timeout(6000)
        else:
            edit = page.locator("#lazyResumeHead .edit, .resumeHeadline .edit").first
            if not await edit.count():
                edit = page.locator(".widgetHead:has-text('Resume headline') .edit").first
            if not await edit.count():
                return {"ok": False, "reason": "Resume headline edit button not found - selector needs updating."}
            await edit.click()
            box = page.locator("textarea#resumeHeadlineTxt, form textarea").first
            await box.wait_for(timeout=10000)
            original = await box.input_value()
            if not original.strip():
                return {"ok": False, "reason": "Resume headline is empty - add one on Naukri first."}
            # type a space and delete it, so Save is enabled but text is identical
            await box.click()
            await page.keyboard.press("End")
            await page.keyboard.type(" ")
            await page.wait_for_timeout(400)
            await page.keyboard.press("Backspace")
            if await box.input_value() != original:
                await box.fill(original)
            await page.locator("form button:has-text('Save'), button[type='submit']:has-text('Save')").first.click()
            await page.wait_for_timeout(3000)

        await page.reload(wait_until="domcontentloaded")
        await page.wait_for_timeout(3000)
        last = await first_text(page, [".mod-date-val", "[class*='mod-date']", "[class*='lastUpdated']"])
        return {"ok": True, "method": method, "profile_last_updated": last or "(could not read)"}
    finally:
        await page.close()
