"""Match an application-form question to a saved answer."""

import re

from .config import load_answers


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").lower()).strip()


def find_answer(question: str, answers: dict | None = None) -> str | None:
    """Return the saved answer for a form question, or None if unknown.

    - "How many years of experience do you have with AWS?" -> years_of_experience["aws"]
      (the longest matching skill wins, so "azure devops" beats "azure").
    - Any other question -> the longest key in "answers" found in the question.
    """
    answers = answers if answers is not None else load_answers()
    q = _norm(question)
    if not q:
        return None

    if "year" in q and ("experience" in q or "exp" in q or "worked" in q):
        skills = {_norm(k): v for k, v in answers.get("years_of_experience", {}).items()}
        hits = [(k, v) for k, v in skills.items() if k != "default" and k in q]
        if hits:
            return str(max(hits, key=lambda kv: len(kv[0]))[1])
        if "default" in skills:
            return str(skills["default"])

    general = {_norm(k): v for k, v in answers.get("answers", {}).items()}
    hits = [(k, v) for k, v in general.items() if k and k in q]
    if hits:
        return str(max(hits, key=lambda kv: len(kv[0]))[1])
    return None
