"""LinkedIn: login, job search, job details, Easy Apply, posting."""

import random
import re
from urllib.parse import urlencode

from playwright.async_api import Page

from core.browser import Browsers, NotLoggedIn, first_text, save_debug, wait_for_login
from sites.forms import fill_form, set_field

SITE = "linkedin"
BASE = "https://www.linkedin.com"
# old layout: <div role="dialog">; new layout: native <dialog data-testid="dialog" open>
DIALOG = "dialog[open], div[role='dialog']"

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
# Works on both job page layouts. The new one has obfuscated classes, so it is read
# from stable things: the page <title> ("Title | Company | LinkedIn"), the line
# under the title ("City, State, India · Posted 1 day ago · ..."), the
# "About the job" heading and the apply button's aria-label.
DETAILS_JS = r"""() => {
  const txt = e => ((e && e.innerText) || '').trim();
  const parts = document.title.replace(/\s*\|\s*LinkedIn\s*$/, '').split(' | ');
  let description = '';
  const h2 = [...document.querySelectorAll('h2')].find(e => txt(e) === 'About the job');
  // the description is the text of the section that holds the "About the job" heading
  if (h2) {
    let n = h2.parentElement;
    for (let i = 0; n && i < 6 && txt(n).length <= txt(h2).length + 20; i++) n = n.parentElement;
    if (n) description = txt(n).replace(/^About the job\s*/, '').replace(/\s*…\s*more\s*$/, '');
  }
  const meta = [...document.querySelectorAll('p')].map(txt)
      .find(t => / · /.test(t) && /(ago|Reposted|Posted|applicants|clicked apply)/i.test(t)) || '';
  const apply = [...document.querySelectorAll('button, a')].map(e => ({
      text: txt(e), label: e.getAttribute('aria-label') || ''}))
    .filter(x => /^(easy apply|apply|applied)\b/i.test(x.text) || /apply/i.test(x.label))
    .filter(x => x.text.length < 40);
  return {title: parts[0] || '', company: parts[1] || '', location: meta.split(' · ')[0] || '',
          description, apply,
          applied: /\bApplied\s+\d+\s+(minute|hour|day|week|month)s?\s+ago/i.test(document.body.innerText)};
}"""


def _apply_type_from(apply: list[dict], applied: bool) -> str:
    if applied or any(x["text"].lower().startswith("applied") for x in apply):
        return "already_applied"
    if any("easy apply" in (x["label"] + " " + x["text"]).lower() for x in apply):
        return "easy_apply"
    if apply:
        return "external"
    return "closed_or_unknown"


async def job_details(b: Browsers, job_id: str) -> dict:
    page = await b.new_page(SITE)
    try:
        await b.goto(page, SITE, f"{BASE}/jobs/view/{job_id}/")
        if _logged_out(page.url):
            raise NotLoggedIn(SITE)
        for more in ("button:has-text('See more')", "[data-testid='expandable-text-button']",
                     "button.jobs-description__footer-button"):
            btn = page.locator(more).first
            if await btn.count():
                try:
                    await btn.click(timeout=2000)
                    await page.wait_for_timeout(500)
                except Exception:
                    pass
        d = await page.evaluate(DETAILS_JS)
        description = d["description"] or await first_text(
            page, ["#job-details", ".jobs-description__content", ".jobs-box__html-content"], first_line=False)
        if not description:
            await save_debug(page, "linkedin_job")
        return {
            "site": SITE, "job_id": job_id, "url": f"{BASE}/jobs/view/{job_id}/",
            "title": d["title"], "company": d["company"], "location": d["location"],
            "apply_type": _apply_type_from(d["apply"], d["applied"]),
            "description": description[:8000],
        }
    finally:
        await page.close()


# ---------------------------------------------------------------- Easy Apply
# Buttons are found by aria-label (old layout) or by visible text (new layout).
BTN_NEXT = re.compile(r"^(next|continue|continue to next step)$", re.I)
BTN_REVIEW = re.compile(r"^review( your application)?$", re.I)
BTN_SUBMIT = re.compile(r"^submit( application)?$", re.I)
SENT = re.compile(r"application (was )?sent|you applied|applied to", re.I)


def _dialog():
    return _apply_page.locator(DIALOG).first


async def _button(pattern: re.Pattern):
    """Visible button in the dialog whose aria-label or text matches pattern."""
    btn = _dialog().get_by_role("button", name=pattern)
    for i in range(await btn.count()):
        if await btn.nth(i).is_visible():
            return btn.nth(i)
    return None


async def _dialog_state() -> dict:
    dialog = _dialog()
    result = await fill_form(_apply_page, dialog)
    errors = [t.strip() for t in await dialog.locator(
        ".artdeco-inline-feedback--error, [role='alert'], [id$='-error']").all_inner_texts() if t.strip()]
    progress = ""
    m = re.search(r"\d+\s*/\s*\d+\s*pages|\d+%", await dialog.inner_text())
    if m:
        progress = m.group(0)
    if await _button(BTN_SUBMIT):
        # don't follow every company you apply to
        follow = dialog.get_by_role("checkbox", name=re.compile("follow", re.I))
        for i in range(await follow.count()):
            if await follow.nth(i).is_checked():
                try:
                    await follow.nth(i).uncheck()
                except Exception:
                    pass
        review = (await dialog.inner_text())[:3000]
        return {"job_id": _apply_job, "step": "review - show this to the user; submit only after they approve",
                "progress": progress, **result, "validation_errors": errors, "review_text": review}
    if await _button(BTN_REVIEW):
        step = "last form step - call linkedin_next_step to reach review"
    else:
        step = "form step - call linkedin_next_step when unanswered is empty"
    return {"job_id": _apply_job, "step": step, "progress": progress, **result, "validation_errors": errors}


async def start_easy_apply(b: Browsers, job_id: str) -> dict:
    global _apply_page, _apply_job
    await cancel_easy_apply()
    _apply_page = await b.new_page(SITE)
    _apply_job = job_id
    await b.goto(_apply_page, SITE, f"{BASE}/jobs/view/{job_id}/")
    if _logged_out(_apply_page.url):
        raise NotLoggedIn(SITE)
    btn = _apply_page.locator("button[aria-label*='Easy Apply'], a[aria-label*='Easy Apply'], "
                              "button.jobs-apply-button:has-text('Easy Apply')").first
    if not await btn.count():
        btn = _apply_page.get_by_role("button", name=re.compile(r"^Easy Apply", re.I)).first
    if not await btn.count():
        await cancel_easy_apply()
        return {"job_id": job_id, "status": "no_easy_apply",
                "message": "This job applies on the company website - apply manually."}
    await btn.click()
    try:
        await _apply_page.wait_for_selector(DIALOG, timeout=15000)
    except Exception:
        await save_debug(_apply_page, "linkedin_easy_apply")
        await cancel_easy_apply()
        return {"job_id": job_id, "status": "error",
                "message": "Easy Apply form did not open - page saved to the debug folder."}
    await _apply_page.wait_for_timeout(1500)
    return await _dialog_state()


async def answer(field_label: str, value: str) -> str:
    if not _apply_page:
        return "No LinkedIn application in progress."
    return await set_field(_apply_page, _dialog(), field_label, value)


async def next_step() -> dict:
    """Click Next / Review - never Submit."""
    if not _apply_page:
        return {"error": "No LinkedIn application in progress."}
    for pattern in (BTN_NEXT, BTN_REVIEW):
        btn = await _button(pattern)
        if btn:
            await btn.click()
            await _apply_page.wait_for_timeout(2000)
            return await _dialog_state()
    if not await _button(BTN_SUBMIT):
        await save_debug(_apply_page, "linkedin_easy_apply_step")
    return await _dialog_state()


async def _verify_applied() -> bool:
    try:
        await _apply_page.goto(f"{BASE}/jobs/view/{_apply_job}/", wait_until="domcontentloaded")
        await _apply_page.wait_for_timeout(3000)
        d = await _apply_page.evaluate(DETAILS_JS)
        return _apply_type_from(d["apply"], d["applied"]) == "already_applied"
    except Exception:
        return False


async def submit() -> dict:
    if not _apply_page:
        return {"status": "error", "message": "No LinkedIn application in progress."}
    btn = await _button(BTN_SUBMIT)
    if not btn:
        return {"status": "not_ready", "message": "Not on the review step yet - call linkedin_next_step."}
    await btn.click()
    await _apply_page.wait_for_timeout(4000)
    job = _apply_job
    ok = await _apply_page.get_by_text(SENT).count() > 0 or await _verify_applied()
    await cancel_easy_apply()
    if ok:
        return {"status": "applied", "job_id": job}
    return {"status": "check_manually", "job_id": job,
            "message": "Clicked Submit but could not confirm. Check LinkedIn > My Jobs > Applied."}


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
