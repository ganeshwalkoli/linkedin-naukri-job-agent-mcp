"""Generic form filling for application dialogs (used by LinkedIn Easy Apply)."""

from playwright.async_api import Locator, Page

from core.answers import find_answer

LABEL_JS = """e => {
  if (e.id) { const l = document.querySelector(`label[for="${CSS.escape(e.id)}"]`); if (l) return l.innerText.trim(); }
  const wrap = e.closest('label'); if (wrap) return wrap.innerText.trim();
  return (e.getAttribute('aria-label') || e.getAttribute('placeholder') || e.name || 'unknown field').trim();
}"""


GROUP_LABEL_JS = """g => {
  const lg = g.querySelector('legend'); if (lg) return lg.innerText.trim();
  const id = g.getAttribute('aria-labelledby');
  if (id) { const e = document.getElementById(id.split(' ')[0]); if (e) return e.innerText.trim(); }
  return (g.getAttribute('aria-label') || '').trim();
}"""


async def label_for(el: Locator) -> str:
    return (await el.evaluate(LABEL_JS)).split("\n")[0].strip()


async def fill_form(page: Page, scope: Locator) -> dict:
    """Fill every visible field inside `scope` that has a saved answer.
    Returns {"filled": [...], "unanswered": [...]}. Never clicks submit."""
    filled, missing = [], []

    # text, number, phone inputs and textareas
    inputs = scope.locator("input[type='text'], input[type='number'], input[type='tel'], "
                           "input[type='email'], input:not([type]), textarea")
    for i in range(await inputs.count()):
        el = inputs.nth(i)
        if not await el.is_visible():
            continue
        label = await label_for(el)
        current = (await el.input_value()).strip()
        if current:
            filled.append(f"{label} = {current} (already filled)")
            continue
        val = find_answer(label)
        if val is None:
            missing.append({"field": label, "type": "text"})
            continue
        await el.fill(val)
        await page.wait_for_timeout(700)
        # typeahead fields (city etc.) need a suggestion picked
        option = page.locator("[role='listbox'] [role='option']").first
        if await option.count() and await option.is_visible():
            await option.click()
        filled.append(f"{label} = {val}")

    # dropdowns
    selects = scope.locator("select")
    for i in range(await selects.count()):
        el = selects.nth(i)
        if not await el.is_visible():
            continue
        label = await label_for(el)
        options = [o.strip() for o in await el.evaluate("s => [...s.options].map(o => o.text)")]
        current = await el.evaluate("s => s.options[s.selectedIndex] ? s.options[s.selectedIndex].text : ''")
        if current and not current.lower().startswith("select"):
            filled.append(f"{label} = {current.strip()} (already selected)")
            continue
        val = find_answer(label)
        pick = None
        if val is not None:
            pick = next((o for o in options if o.lower() == val.lower()), None) or \
                   next((o for o in options if val.lower() in o.lower()), None)
        if pick:
            await el.select_option(label=pick)
            filled.append(f"{label} = {pick}")
        else:
            missing.append({"field": label, "type": "dropdown", "options": options})

    # radio groups (Yes/No questions): <fieldset> (old layout) or role=radiogroup (new)
    groups = scope.locator("fieldset, [role='radiogroup']")
    for i in range(await groups.count()):
        fs = groups.nth(i)
        radios = fs.locator("input[type='radio']")
        if not await radios.count() or not await fs.is_visible():
            continue
        q = (await fs.evaluate(GROUP_LABEL_JS)).split("\n")[0].strip() or "radio question"
        if await fs.locator("input[type='radio']:checked").count():
            filled.append(f"{q} = (already chosen)")
            continue
        labels = fs.locator("label")
        names = [(await labels.nth(j).inner_text()).strip() for j in range(await labels.count())]
        val = find_answer(q)
        idx = next((j for j, n in enumerate(names) if val and n.lower() == val.lower()), None)
        if idx is None:
            missing.append({"field": q, "type": "choice", "options": names})
            continue
        await labels.nth(idx).click()
        filled.append(f"{q} = {names[idx]}")

    return {"filled": filled, "unanswered": missing}


async def set_field(page: Page, scope: Locator, field_label: str, value: str) -> str:
    """Fill one field (text, dropdown or radio) whose label contains field_label."""
    target = field_label.lower()
    els = scope.locator("input:not([type='radio']):not([type='checkbox']):not([type='file']), textarea, select")
    for i in range(await els.count()):
        el = els.nth(i)
        if not await el.is_visible():
            continue
        if target in (await label_for(el)).lower():
            if await el.evaluate("e => e.tagName") == "SELECT":
                await el.select_option(label=value)
            else:
                await el.fill(value)
                await page.wait_for_timeout(700)
                option = page.locator("[role='listbox'] [role='option']").first
                if await option.count() and await option.is_visible():
                    await option.click()
            return f"Set '{field_label}' = {value}"
    groups = scope.locator("fieldset, [role='radiogroup']")
    for i in range(await groups.count()):
        fs = groups.nth(i)
        if target in ((await fs.inner_text()) + " " + await fs.evaluate(GROUP_LABEL_JS)).lower():
            labels = fs.locator("label")
            for j in range(await labels.count()):
                if (await labels.nth(j).inner_text()).strip().lower() == value.lower():
                    await labels.nth(j).click()
                    return f"Chose '{value}' for '{field_label}'"
    return f"Field '{field_label}' not found on this step."
