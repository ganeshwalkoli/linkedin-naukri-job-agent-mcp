"""Config + paths.

Personal data (browser logins, tracker DB, answers, resume) lives OUTSIDE the
repo in ~/.job-agent/ (override with JOB_AGENT_HOME), so nothing private can be
committed by accident.
"""

import copy
import json
import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("JOB_AGENT_HOME", Path.home() / ".job-agent")).expanduser()
DATA_DIR.mkdir(parents=True, exist_ok=True)

DEFAULTS = {
    "search": {
        "sites": ["linkedin", "naukri"],
        "roles": ["DevOps Engineer"],
        "locations": ["Mumbai"],
        "experience_years": 4,
        "posted_within_days": 3,
        "max_results_per_search": 25,
        "linkedin_easy_apply_only": False,
    },
    "limits": {
        "max_applications_per_day": 15,
        "min_delay_seconds": 8,
        "max_delay_seconds": 20,
    },
    "browser": {"channel": "chrome", "headless": False},
    "naukri": {"refresh_method": "headline", "resume_path": ""},
    "profile": {"resume_markdown": str(DATA_DIR / "resume.md")},
}


def _merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def config_path() -> Path:
    """config.yaml in ~/.job-agent/ wins, then the repo's config.yaml."""
    for p in (DATA_DIR / "config.yaml", ROOT / "config.yaml"):
        if p.exists():
            return p
    return ROOT / "config.example.yaml"


def load_config() -> dict:
    p = config_path()
    data = yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else {}
    return _merge(DEFAULTS, data or {})


def answers_path() -> Path:
    for p in (DATA_DIR / "answers.json", ROOT / "answers.json"):
        if p.exists():
            return p
    return ROOT / "answers.example.json"


def load_answers() -> dict:
    p = answers_path()
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
