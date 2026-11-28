"""Match an application-form question to a saved answer."""

import re

from .config import load_answers


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").lower()).strip()


_EXP_PHRASE = re.compile(r"years?\s+of\s+((total|overall|professional|relevant|work|working)\s+)*(experience|exp)\b")
# "... with Java", "... in Golang", "... using Ansible", "... worked on Kafka"
_NAMES_A_SKILL = re.compile(r"\b(with|in|using|on)\s+(?!(it|the|this|a|an|industry|total|overall)\b)[a-z0-9]")
_GENERIC = ("total", "overall")


def _has_word(key: str, text: str) -> bool:
    """Whole-word match, so 'git' doesn't match 'digital' and 'aws' doesn't match 'laws'."""
    return re.search(rf"(?<![a-z0-9]){re.escape(key)}(?![a-z0-9])", text) is not None


def find_answer(question: str, answers: dict | None = None) -> str | None:
    """Return the saved answer for a form question, or None if unknown.

    - "How many years of experience do you have with AWS?" -> years_of_experience["aws"]
      (the longest matching skill wins, so "azure devops" beats "azure").
    - "Total years of experience?" / "How many years of work experience do you have?"
      -> years_of_experience["default"].
    - "How many years of experience with Java?" when "java" is not listed -> None,
      so the user is asked instead of a made-up number going to the employer.
    - Any other question -> the longest key in "answers" found in the question.
    """
    answers = answers if answers is not None else load_answers()
    q = _norm(question)
    if not q:
        return None

    if "year" in q and ("experience" in q or "exp" in q or "worked" in q):
        skills = {_norm(k): v for k, v in answers.get("years_of_experience", {}).items()}
        hits = [(k, v) for k, v in skills.items() if k != "default" and _has_word(k, q)]
        if hits:
            return str(max(hits, key=lambda kv: len(kv[0]))[1])
        rest = _EXP_PHRASE.sub(" ", q)
        names_a_skill = _NAMES_A_SKILL.search(rest) is not None
        if "default" in skills and (any(g in q for g in _GENERIC) or not names_a_skill):
            return str(skills["default"])
        return None   # a skill we have no number for - ask the user

    general = {_norm(k): v for k, v in answers.get("answers", {}).items()}
    hits = [(k, v) for k, v in general.items() if k and k in q]
    if hits:
        return str(max(hits, key=lambda kv: len(kv[0]))[1])
    return None
