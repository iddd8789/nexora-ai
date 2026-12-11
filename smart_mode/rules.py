"""Custom reply rules and sender matching.

Arabic text arrives with diacritics, tatweel, alef/ya/ta-marbuta variants and
Arabic-Indic digits. Both the rule pattern and the incoming message go through
``normalize_text`` before comparison so "السلام عليكم" matches "السَّلَامُ
عَلَيْكُمْ" and "عليكم" matches "عليکم".
"""
from __future__ import annotations

import re

_DIACRITICS = re.compile(r"[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed\u0640]")
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_LETTER_VARIANTS = str.maketrans({
    "أ": "ا",
    "إ": "ا",
    "آ": "ا",
    "ٱ": "ا",
    "ى": "ي",
    "ئ": "ي",
    "ؤ": "و",
    "ة": "ه",
})
_SPACES = re.compile(r"\s+")


def normalize_text(text) -> str:
    """Lowercase, strip diacritics, unify Arabic letter forms and digits."""
    if text is None:
        return ""
    value = _DIACRITICS.sub("", str(text)).translate(_DIGITS).translate(_LETTER_VARIANTS)
    value = value.replace("\u200c", "").replace("\u200f", "").replace("\u200e", "")
    value = _SPACES.sub(" ", value).strip().lower()
    return value


def rule_matches(rule: dict, text: str) -> bool:
    pattern = normalize_text(rule.get("pattern"))
    haystack = normalize_text(text)
    if not pattern or not haystack:
        return False
    kind = rule.get("match") or "contains"
    if kind == "exact":
        return haystack == pattern
    if kind == "startswith":
        return haystack.startswith(pattern)
    if kind == "regex":
        try:
            return re.search(rule.get("pattern") or "", text or "", re.IGNORECASE) is not None
        except re.error:
            return False
    return pattern in haystack


def find_rule(rules, text):
    """First enabled rule that matches, in the order the user defined them."""
    for rule in rules or []:
        if not rule.get("enabled", True):
            continue
        if rule_matches(rule, text):
            return rule
    return None


def entry_matches(entries, sender_id=None, username=None) -> bool:
    """Is this sender listed in an allow/block/only list?"""
    wanted = {str(sender_id) if sender_id is not None else ""}
    if username:
        wanted.add("@" + str(username).lstrip("@").lower())
    wanted.discard("")
    for entry in entries or []:
        if str(entry).strip().lower() in {item.lower() for item in wanted}:
            return True
    return False
