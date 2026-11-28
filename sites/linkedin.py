"""LinkedIn: login, job search, job details, Easy Apply, posting."""

import random
import re
from urllib.parse import urlencode

from playwright.async_api import Page

from core.browser import Browsers, NotLoggedIn, first_text, save_debug, wait_for_login
from sites.forms import fill_form, set_field

SITE = "linkedin"
BASE = "https://www.linkedin.com"
DIALOG = "div[role='dialog']"

_apply_page: Page | None = None
_apply_job: str | None = None


def _logged_out(url: str) -> bool:
    return any(x in url for x in ("/login", "/authwall", "/checkpoint", "/uas/", "/signup"))


def _logged_in(url: str) -> bool:
    return "/feed" in url and not _logged_out(url)


# ---------------------------------------------------------------- login
async def _check_login(b: Browsers) -> bool:
    page = await b.new_page(SITE)
    try:
        await page.goto(f"{BASE}/feed/", wait_until="domcontentloaded")
        await page.wait_for_timeout(3000)
        return _logged_in(page.url)
    finally:
        await page.close()


async def login(b: Browsers, wait_seconds: int = 600) -> str:
    """Log in by hand in your normal browser (no automation, so captchas work).
    The user closes that window after logging in; then the login is verified."""
    if await _check_login(b):
        return "Already logged in to LinkedIn."
    if await b.manual_login(SITE, f"{BASE}/login", wait_seconds):
        return "LinkedIn login saved." if await _check_login(b) else \
            "Still not logged in to LinkedIn. Run login again and close the window only after you see your feed/homepage."
    # no Chrome/Edge installed - fall back to the automated browser
    page = await b.new_page(SITE)
    try:
        await page.goto(f"{BASE}/login")
        ok = await wait_for_login(page, _logged_in, wait_seconds)
        return "LinkedIn login saved." if ok else "Timed out waiting for LinkedIn login. Try again."
    finally:
        await page.close()


# ---------------------------------------------------------------- search
# LinkedIn has two search pages:
#  - old: /jobs/search/  cards are li[data-occludable-job-id]
#  - new: /jobs/search-results/ ("AI search", obfuscated CSS classes) - cards are
#    div[role=button][componentkey="job-card-component-ref-<jobId>"], and the
#    location= parameter is ignored, so the place goes into the search text.
NEW_CARD = "div[role='button'][componentkey^='job-card-component-ref-']"
OLD_CARD = "li[data-occludable-job-id]"
CARD_TEXT_JS = """el => [...el.querySelectorAll('p')].map(p => {
    const a = p.querySelector('span[aria-hidden="true"]');
    return ((a ? a.innerText : p.innerText) || '').trim();
}).filter(t => t && t !== '·')"""
POSTED = re.compile(r"\b(ago|today|just now|yesterday)\b", re.I)


async def _parse_new_card(card) -> dict | None:
    key = await card.get_attribute("componentkey") or ""
    jid = key.rsplit("-", 1)[-1]
    if not jid.isdigit():
        return None
    parts = await card.evaluate(CARD_TEXT_JS)
    return {
        "site": SITE, "job_id": jid,
        "title": parts[0] if parts else "",
        "company": parts[1] if len(parts) > 1 else "",
        "location": parts[2] if len(parts) > 2 else "",
        "posted": next((t for t in parts if POSTED.search(t)), ""),
        "easy_apply": any("Easy Apply" in t for t in parts),
        "url": f"{BASE}/jobs/view/{jid}/",
    }


async def _parse_old_card(card) -> dict | None:
    jid = await card.get_attribute("data-occludable-job-id")
    if not jid:
        return None
    text = await card.inner_text()
    return {
        "site": SITE, "job_id": jid,
        "title": await first_text(card, ["a.job-card-list__title--link", "a.job-card-container__link",
                                         "a[href*='/jobs/view/']", "strong"]),
        "company": await first_text(card, [".artdeco-entity-lockup__subtitle",
                                           ".job-card-container__primary-description"]),
        "location": await first_text(card, [".artdeco-entity-lockup__caption",
                                            ".job-card-container__metadata-wrapper li"]),
        "posted": await first_text(card, ["time"]),
        "easy_apply": "Easy Apply" in text,
        "url": f"{BASE}/jobs/view/{jid}/",
    }


async def search_jobs(b: Browsers, keywords: str, location: str, posted_within_days: float | None = None,
                      easy_apply_only: bool = False, limit: int = 25) -> list[dict]:
    text = f"{keywords} jobs in {location}" if location else keywords
    params = {"keywords": text, "location": location}
    if easy_apply_only:
        params["f_AL"] = "true"
    if posted_within_days:
        params["f_TPR"] = f"r{int(posted_within_days * 86400)}"

    page = await b.new_page(SITE)
    jobs, seen = [], set()
    try:
        for start in range(0, 250, 25):
            if len(jobs) >= limit:
                break
            await b.goto(page, SITE, f"{BASE}/jobs/search/?{urlencode({**params, 'start': start})}")
            if _logged_out(page.url):
                raise NotLoggedIn(SITE)
            await page.wait_for_timeout(2000)
            new_layout = await page.locator(NEW_CARD).count() > 0
            sel, parse = (NEW_CARD, _parse_new_card) if new_layout else (OLD_CARD, _parse_old_card)
            cards = page.locator(sel)
            if await cards.count() == 0:
                if start == 0:
                    await save_debug(page, "linkedin_search")
                break

            # the list loads lazily: keep scrolling the last card into view until no more appear
            added_this_page, i, stalls = 0, 0, 0
            while len(jobs) < limit and stalls < 3:
                n = await cards.count()
                if i >= n:
                    try:
                        await cards.nth(n - 1).scroll_into_view_if_needed(timeout=3000)
                    except Exception:
                        pass
                    await page.wait_for_timeout(random.randint(1200, 2000))
                    stalls = stalls + 1 if await cards.count() == n else 0
                    continue
                card = cards.nth(i)
                i += 1
                try:
                    await card.scroll_into_view_if_needed(timeout=3000)
                    await page.wait_for_timeout(random.randint(150, 350))
                    job = await parse(card)
                except Exception:
                    continue
                if job and job["job_id"] not in seen:
                    seen.add(job["job_id"])
                    jobs.append(job)
                    added_this_page += 1
            if added_this_page < 20:
                break
    finally:
        await page.close()
    return jobs


# ---------------------------------------------------------------- details
async def job_details(b: Browsers, job_id: str) -> dict:
    page = await b.new_page(SITE)
    try:
        await b.goto(page, SITE, f"{BASE}/jobs/view/{job_id}/")
        if _logged_out(page.url):
            raise NotLoggedIn(SITE)
        more = page.locator("button:has-text('See more'), button.jobs-description__footer-button").first
        if await more.count():
            try:
                await more.click(timeout=2000)
            except Exception:
                pass
        apply_btn = page.locator("button.jobs-apply-button, a.jobs-apply-button").first
        btn_text = (await apply_btn.inner_text()).strip() if await apply_btn.count() else ""
        if "Easy Apply" in btn_text:
            apply_type = "easy_apply"
        elif btn_text:
            apply_type = "external"
        elif await page.get_by_text(re.compile(r"Applied\s+\d+", re.I)).count():
            apply_type = "already_applied"
        else:
            apply_type = "closed_or_unknown"
        description = (await first_text(page, ["#job-details", ".jobs-description__content",
                                                ".jobs-box__html-content"], first_line=False))[:8000]
        if not description:
            await save_debug(page, "linkedin_job")
        return {
            "site": SITE, "job_id": job_id, "url": f"{BASE}/jobs/view/{job_id}/",
            "title": await first_text(page, [".job-details-jobs-unified-top-card__job-title", "h1"]),
            "company": await first_text(page, [".job-details-jobs-unified-top-card__company-name"]),
            "location": await first_text(page, [".job-details-jobs-unified-top-card__tertiary-description-container",
                                                ".job-details-jobs-unified-top-card__primary-description-container"]),
            "apply_type": apply_type,
            "description": description,
        }
    finally:
        await page.close()


# ---------------------------------------------------------------- Easy Apply
async def _dialog_state() -> dict:
    p = _apply_page
    dialog = p.locator(DIALOG).first
    result = await fill_form(p, dialog)
    errors = [t.strip() for t in await p.locator(f"{DIALOG} .artdeco-inline-feedback--error").all_inner_texts() if t.strip()]
    if await p.locator(f"{DIALOG} button[aria-label='Submit application']").count():
        # don't follow every company you apply to
        follow = p.locator(f"{DIALOG} input#follow-company-checkbox:checked")
        if await follow.count():
            await p.locator(f"{DIALOG} label[for='follow-company-checkbox']").click()
        step = "review - ready to submit after the user approves"
    elif await p.locator(f"{DIALOG} button[aria-label='Review your application']").count():
        step = "last form step - call linkedin_next_step to reach review"
    else:
        step = "form step - call linkedin_next_step when unanswered is empty"
    return {"job_id": _apply_job, "step": step, **result, "validation_errors": errors}


async def start_easy_apply(b: Browsers, job_id: str) -> dict:
    global _apply_page, _apply_job
    await cancel_easy_apply()
    _apply_page = await b.new_page(SITE)
    _apply_job = job_id
    await b.goto(_apply_page, SITE, f"{BASE}/jobs/view/{job_id}/")
    if _logged_out(_apply_page.url):
        raise NotLoggedIn(SITE)
    btn = _apply_page.locator("button.jobs-apply-button:has-text('Easy Apply')").first
    if not await btn.count():
        await cancel_easy_apply()
        return {"job_id": job_id, "status": "no_easy_apply",
                "message": "This job applies on the company website - apply manually."}
    await btn.click()
    await _apply_page.wait_for_selector(DIALOG, timeout=15000)
    await _apply_page.wait_for_timeout(1500)
    return await _dialog_state()


async def answer(field_label: str, value: str) -> str:
    if not _apply_page:
        return "No LinkedIn application in progress."
    return await set_field(_apply_page, _apply_page.locator(DIALOG).first, field_label, value)


async def next_step() -> dict:
    """Click Next / Review - never Submit."""
    if not _apply_page:
        return {"error": "No LinkedIn application in progress."}
    for aria in ("Continue to next step", "Review your application"):
        btn = _apply_page.locator(f"{DIALOG} button[aria-label='{aria}']")
        if await btn.count():
            await btn.first.click()
            await _apply_page.wait_for_timeout(2000)
            return await _dialog_state()
    return await _dialog_state()


async def submit() -> dict:
    global _apply_page, _apply_job
    if not _apply_page:
        return {"status": "error", "message": "No LinkedIn application in progress."}
    btn = _apply_page.locator(f"{DIALOG} button[aria-label='Submit application']")
    if not await btn.count():
        return {"status": "not_ready", "message": "Not on the review step yet - call linkedin_next_step."}
    await btn.first.click()
    await _apply_page.wait_for_timeout(4000)
    sent = await _apply_page.get_by_text(re.compile(r"application (was )?sent", re.I)).count()
    job = _apply_job
    await cancel_easy_apply()
    if sent:
        return {"status": "applied", "job_id": job}
    return {"status": "check_manually", "job_id": job,
            "message": "Clicked Submit but did not see a confirmation. Check LinkedIn > My Jobs > Applied."}


async def cancel_easy_apply() -> str:
    global _apply_page, _apply_job
    if _apply_page:
        try:
            await _apply_page.close()
        except Exception:
            pass
    _apply_page, _apply_job = None, None
    return "Closed."


# ---------------------------------------------------------------- posting
async def create_post(b: Browsers, text: str) -> str:
    page = await b.new_page(SITE)
    try:
        await b.goto(page, SITE, f"{BASE}/feed/")
        if not _logged_in(page.url):
            raise NotLoggedIn(SITE)
        await page.locator("button.share-box-feed-entry__trigger, button:has-text('Start a post')").first.click()
        editor = page.locator("div[role='textbox'][contenteditable='true']").first
        await editor.wait_for(timeout=10000)
        await editor.click()
        await page.keyboard.type(text, delay=random.randint(15, 40))
        await page.wait_for_timeout(1500)
        await page.locator("button.share-actions__primary-action, button:has-text('Post')").last.click()
        await page.wait_for_timeout(4000)
        return "Post published."
    finally:
        await page.close()
