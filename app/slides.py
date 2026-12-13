"""Slide types: limits, validation of slide definitions and of answers, display helpers."""

from __future__ import annotations

import logging
import re
import secrets
import sqlite3
import unicodedata
from typing import Any

from . import db

logger = logging.getLogger(__name__)

TYPES: dict[str, str] = {
    "single_choice": "Single choice",
    "multiple_choice": "Multiple choice",
    "word_cloud": "Word cloud",
    "open_text": "Open text",
    "likert": "Agree / disagree scale",
    "star_rating": "Star rating",
    "scale_10": "Scale 0 to 10",
}
CHOICE_TYPES = frozenset({"single_choice", "multiple_choice"})
LANGS = ("en", "rw")
LIMITS: dict[str, int] = {
    "title": 200, "text": 300, "help": 300, "option": 120, "options_min": 2, "options_max": 12,
    "word": 25, "max_words_min": 1, "max_words_max": 5, "max_words_default": 3,
    "max_length_min": 20, "max_length_max": 500, "max_length_default": 280,
    "scale_label": 60, "slides": 100, "hidden_words": 200,
}
OPTION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,24}$")
_SPACE_RE = re.compile(r"\s+")


class Invalid(ValueError):
    """A request value failed validation; `code` is the API error code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def collapse(text: str) -> str:
    """Trim and collapse inner whitespace to single spaces."""
    return _SPACE_RE.sub(" ", text).strip()


def word_key(text: str) -> str:
    """Word-cloud counting key: lowercase, collapsed, no leading/trailing punctuation."""
    word = collapse(text).lower()
    start, end = 0, len(word)

    def edge(char: str) -> bool:
        return char.isspace() or unicodedata.category(char).startswith("P")

    while start < end and edge(word[start]):
        start += 1
    while end > start and edge(word[end - 1]):
        end -= 1
    return word[start:end]


def is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def default_settings(kind: str) -> dict[str, Any]:
    if kind == "multiple_choice":
        return {"max_choices": None}
    if kind == "word_cloud":
        return {"max_words": LIMITS["max_words_default"], "hidden_words": []}
    if kind == "open_text":
        return {"max_length": LIMITS["max_length_default"]}
    if kind == "scale_10":
        return {"low_label": {"en": "", "rw": ""}, "high_label": {"en": "", "rw": ""}}
    return {}


# --- slide definitions (admin) ------------------------------------------------------------

def _pair(value: Any, base: dict[str, str], limit: int, code: str) -> dict[str, str]:
    """An {en, rw} text pair; keys left out keep their current value."""
    if value is None:
        return dict(base)
    if not isinstance(value, dict):
        raise Invalid(code)
    out = dict(base)
    for lang in LANGS:
        if lang not in value:
            continue
        text = value[lang]
        if text is None:
            text = ""
        if not isinstance(text, str):
            raise Invalid(code)
        text = text.strip()
        if len(text) > limit:
            raise Invalid(code)
        out[lang] = text
    return out


def _options(value: Any) -> list[dict[str, str]]:
    if not isinstance(value, list):
        raise Invalid("invalid_options")
    if not LIMITS["options_min"] <= len(value) <= LIMITS["options_max"]:
        raise Invalid("invalid_options")
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, dict):
            raise Invalid("invalid_options")
        label = _pair(item, {"en": "", "rw": ""}, LIMITS["option"], "invalid_options")
        if not label["en"] and not label["rw"]:
            raise Invalid("invalid_options")
        oid = item.get("id")
        if oid in (None, ""):
            oid = "o" + secrets.token_hex(3)
            while oid in seen:
                oid = "o" + secrets.token_hex(3)
        elif not isinstance(oid, str) or not OPTION_ID_RE.match(oid) or oid in seen:
            raise Invalid("invalid_options")
        seen.add(oid)
        out.append({"id": oid, "en": label["en"], "rw": label["rw"]})
    return out


def _bounded(value: Any, low: int, high: int) -> int:
    if not is_int(value) or not low <= value <= high:
        raise Invalid("invalid_settings")
    return int(value)


def _settings(kind: str, value: Any, base: dict[str, Any]) -> dict[str, Any]:
    """Merge `value` over the current settings and validate the result for the type."""
    if value is None:
        value = {}
    if not isinstance(value, dict):
        raise Invalid("invalid_settings")
    merged = {**default_settings(kind), **base, **value}
    if kind == "multiple_choice":
        top = merged.get("max_choices")
        return {"max_choices": None if top is None else _bounded(top, 1, LIMITS["options_max"])}
    if kind == "word_cloud":
        hidden = merged.get("hidden_words")
        if not isinstance(hidden, list) or not all(isinstance(w, str) for w in hidden):
            raise Invalid("invalid_settings")
        words = sorted({word_key(w) for w in hidden} - {""})[: LIMITS["hidden_words"]]
        return {"max_words": _bounded(merged.get("max_words"), LIMITS["max_words_min"],
                                      LIMITS["max_words_max"]),
                "hidden_words": words}
    if kind == "open_text":
        return {"max_length": _bounded(merged.get("max_length"), LIMITS["max_length_min"],
                                       LIMITS["max_length_max"])}
    if kind == "scale_10":
        blank = {"en": "", "rw": ""}
        return {key: _pair(merged.get(key), blank, LIMITS["scale_label"], "invalid_settings")
                for key in ("low_label", "high_label")}
    return {}


def clean_slide(data: Any, current: dict[str, Any] | None = None) -> dict[str, Any]:
    """Validate a slide body; `current` (a parsed slide) makes it an update.

    Returns {type, text, help, options, settings}. Raises Invalid or, for a type change,
    Invalid("type_locked").
    """
    if not isinstance(data, dict):
        raise Invalid("invalid")
    if current is None:
        kind = data.get("type")
        if kind not in TYPES:
            raise Invalid("invalid_type")
        base: dict[str, Any] = {"text": {"en": "", "rw": ""}, "help": {"en": "", "rw": ""},
                                "options": [], "settings": {}}
    else:
        kind = current["type"]
        if "type" in data and data["type"] != kind:
            raise Invalid("type_locked")
        base = current
    text = _pair(data.get("text"), base["text"], LIMITS["text"], "invalid_text")
    if not text["en"] and not text["rw"]:
        raise Invalid("invalid_text")
    help_text = _pair(data.get("help"), base["help"], LIMITS["help"], "invalid_help")
    options: list[dict[str, str]] = []
    if kind in CHOICE_TYPES:
        if "options" in data or current is None:
            options = _options(data.get("options"))
        else:
            options = base["options"]
    settings = _settings(kind, data.get("settings"), base["settings"])
    if kind in CHOICE_TYPES:
        key = _answer_key(kind, data.get("settings"), base["settings"], options, settings)
        if key is not None:
            settings["correct"] = key
    return {"type": kind, "text": text, "help": help_text, "options": options,
            "settings": settings}


def _answer_key(kind: str, sent: Any, base: dict[str, Any], options: list[dict[str, str]],
                settings: dict[str, Any]) -> str | list[str] | None:
    """The quiz answer key of a choice slide: one option id, or the ids of a multiple choice.

    A key sent in the body must fit the options; a stored key keeps only the options that still
    exist. None means the slide is a poll question, not a test question.
    """
    ids = [o["id"] for o in options]
    strict = isinstance(sent, dict) and "correct" in sent
    value = sent["correct"] if strict else base.get("correct")
    if value is None or value == "" or value == []:
        return None
    if kind == "single_choice":
        if isinstance(value, str) and value in ids:
            return value
        if strict:
            raise Invalid("invalid_correct")
        return None
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise Invalid("invalid_correct")
    if strict and (len(set(value)) != len(value) or any(v not in ids for v in value)):
        raise Invalid("invalid_correct")
    key = [oid for oid in ids if oid in value]
    top = settings.get("max_choices")
    if key and isinstance(top, int) and is_int(top) and len(key) > top:
        if strict:
            raise Invalid("invalid_correct")
        return None
    return key or None


def is_quiz(slide: dict[str, Any]) -> bool:
    """A test question: a choice slide with an answer key."""
    return slide["type"] in CHOICE_TYPES and bool(slide["settings"].get("correct"))


def is_right(slide: dict[str, Any], value: Any) -> bool:
    key = slide["settings"].get("correct")
    if slide["type"] == "single_choice":
        return isinstance(value, str) and value == key
    return isinstance(value, list) and isinstance(key, list) and sorted(value) == sorted(key)


# --- stored slides --------------------------------------------------------------------------

def parse(row: sqlite3.Row) -> dict[str, Any]:
    """A slides row as a dict with decoded JSON and defaults filled in."""
    kind = row["type"]
    stored = db.loads(row["settings"], {})
    settings = {**default_settings(kind), **(stored if isinstance(stored, dict) else {})}
    options = db.loads(row["options"], [])
    return {"id": row["id"], "presentation_id": row["presentation_id"],
            "position": row["position"], "type": kind,
            "text": {"en": row["text_en"], "rw": row["text_rw"]},
            "help": {"en": row["help_en"], "rw": row["help_rw"]},
            "options": options if isinstance(options, list) else [],
            "settings": settings, "voting_open": bool(row["voting_open"])}


def max_choices(slide: dict[str, Any]) -> int:
    """The effective limit for a multiple-choice slide (null means every option)."""
    total = len(slide["options"])
    top = slide["settings"].get("max_choices")
    return total if not is_int(top) else max(1, min(int(top), total))


def public_settings(slide: dict[str, Any]) -> dict[str, Any]:
    """Settings a phone needs; never the moderation list."""
    kind, settings = slide["type"], slide["settings"]
    if kind == "multiple_choice":
        return {"max_choices": max_choices(slide)}
    if kind == "word_cloud":
        return {"max_words": settings["max_words"]}
    if kind == "open_text":
        return {"max_length": settings["max_length"]}
    if kind == "scale_10":
        return {"low_label": settings["low_label"], "high_label": settings["high_label"]}
    return {}


def phone_view(slide: dict[str, Any], index: int, total: int) -> dict[str, Any]:
    return {"id": slide["id"], "type": slide["type"], "index": index, "total": total,
            "text": slide["text"], "help": slide["help"],
            "options": [{"id": o["id"], "en": o["en"], "rw": o["rw"]} for o in slide["options"]],
            "settings": public_settings(slide), "voting_open": slide["voting_open"],
            "quiz": is_quiz(slide)}


# --- answers --------------------------------------------------------------------------------

def _choice_ids(slide: dict[str, Any]) -> list[str]:
    return [o["id"] for o in slide["options"]]


def clean_answer(slide: dict[str, Any], value: Any) -> Any:
    """Validate and normalise an answer for the slide; raises Invalid("invalid")."""
    kind = slide["type"]
    if kind == "single_choice":
        if isinstance(value, str) and value in _choice_ids(slide):
            return value
    elif kind == "multiple_choice":
        ids = _choice_ids(slide)
        if (isinstance(value, list) and 1 <= len(value) <= max_choices(slide)
                and all(isinstance(v, str) and v in ids for v in value)
                and len(set(value)) == len(value)):
            return [oid for oid in ids if oid in value]
    elif kind == "word_cloud":
        return _clean_words(slide, value)
    elif kind == "open_text":
        if isinstance(value, str):
            text = value.replace("\r\n", "\n").replace("\r", "\n").strip()
            if 1 <= len(text) <= slide["settings"]["max_length"]:
                return text
    elif kind in ("likert", "star_rating"):
        if is_int(value) and 1 <= value <= 5:
            return int(value)
    elif kind == "scale_10" and is_int(value) and 0 <= value <= 10:
        return int(value)
    raise Invalid("invalid")


def _clean_words(slide: dict[str, Any], value: Any) -> list[str]:
    if not isinstance(value, list) or len(value) > 20:
        raise Invalid("invalid")
    words: list[str] = []
    keys: set[str] = set()
    for item in value:
        if not isinstance(item, str):
            raise Invalid("invalid")
        word = collapse(item)
        key = word_key(word)
        if not key:  # an empty or punctuation-only box is skipped
            continue
        if len(word) > LIMITS["word"]:
            raise Invalid("invalid")
        if key not in keys:
            keys.add(key)
            words.append(word)
    if not 1 <= len(words) <= slide["settings"]["max_words"]:
        raise Invalid("invalid")
    return words


def label(option: dict[str, str], languages: list[str]) -> str:
    """An option label in the first language that has one."""
    for lang in [*languages, *LANGS]:
        if option.get(lang):
            return option[lang]
    return option.get("id", "")


def readable(slide: dict[str, Any], value: Any, languages: list[str]) -> str:
    """An answer as text for the CSV export."""
    if slide["type"] in CHOICE_TYPES:
        by_id = {o["id"]: o for o in slide["options"]}
        chosen = value if isinstance(value, list) else [value]
        return "; ".join(label(by_id[v], languages) if v in by_id else str(v) for v in chosen)
    if isinstance(value, list):
        return "; ".join(str(v) for v in value)
    return "" if value is None else str(value)
