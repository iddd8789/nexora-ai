"""Gemini call used to draft one Smart Mode reply.

Two optional built-in tools are wired in, each with a different price story on
the Gemini free tier (checked against ai.google.dev/gemini-api/docs/pricing):

* ``url_context`` - free of charge, works on gemini-3.5-flash-lite. When the
  incoming message contains a link, Gemini reads that page before answering.
* ``google_search`` - Grounding with Google Search. The per-model pricing table
  marks it "Not available" on the free tier for gemini-3.5-flash-lite (it can
  only be tested in AI Studio); on the paid tier it gets 5,000 free search
  requests per month shared across Gemini 3+ models, then $14 per 1,000, with a
  default cap of 1,500 requests/day. So it stays off unless the owner turns it
  on, and a rejection falls back to a plain answer instead of failing.
"""
from __future__ import annotations

import logging
import os
import re

import requests

from .persona import build_contents, build_system_prompt, clean_reply, detect_language, now_context

log = logging.getLogger("smart_mode.ai")

GEMINI = os.environ.get("GEMINI_API_BASE", "https://generativelanguage.googleapis.com/v1beta")
URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
MAX_LINKS = 3


def find_links(text):
    seen = []
    for match in URL_RE.findall(text or ""):
        url = match.rstrip(").,،؛:!?")
        if url not in seen:
            seen.append(url)
        if len(seen) >= MAX_LINKS:
            break
    return seen


def build_tools(cfg, text):
    """The built-in tools this request may use."""
    tools = []
    if (cfg.get("search") or False):
        tools.append({"google_search": {}})
    if (cfg.get("read_links", True) and find_links(text)):
        tools.append({"url_context": {}})
    return tools


def parse_grounding(data):
    """Pull cited sources and search queries out of the response."""
    meta = {"sources": [], "queries": []}
    try:
        candidate = (data.get("candidates") or [{}])[0]
        metadata = candidate.get("groundingMetadata") or {}
        meta["queries"] = list(metadata.get("webSearchQueries") or [])[:5]
        for chunk in metadata.get("groundingChunks") or []:
            web = (chunk or {}).get("web") or {}
            uri, title = web.get("uri"), web.get("title")
            if uri and all(item["uri"] != uri for item in meta["sources"]):
                meta["sources"].append({"uri": uri, "title": title or uri})
            if len(meta["sources"]) >= 4:
                break
    except (AttributeError, TypeError, IndexError):
        pass
    return meta


def _post(url, headers, payload, timeout):
    return requests.post(url, headers=headers, json=payload, timeout=timeout)


def _without(payload, key):
    """A copy of ``payload`` with ``key`` dropped, or None when it was not there."""
    if key == "tools":
        if "tools" not in payload:
            return None
        clone = dict(payload)
        clone.pop("tools", None)
        return clone
    generation = payload.get("generationConfig") or {}
    if key not in generation:
        return None
    clone = dict(payload)
    clone["generationConfig"] = {k: v for k, v in generation.items() if k != key}
    return clone


def _shapes(payload):
    """Request bodies from richest to leanest.

    A model or a key that rejects an optional setting must never cost the owner
    his reply, so each leaner shape is tried only after the richer one fails.
    """
    shapes = [("full", payload)]
    without_tools = _without(payload, "tools")
    if without_tools is not None:
        shapes.append(("no tools", without_tools))
    leanest = _without(without_tools or payload, "thinkingConfig")
    if leanest is not None:
        shapes.append(("no tools, no thinking", leanest))
    return shapes


def generate(
    cfg: dict,
    event,
    history,
    api_key: str,
    model: str = "gemini-3.5-flash-lite",
    timeout: int = 45,
    now_ts=None,
):
    """Return (reply_text, error, meta). ``history`` is [(role, text), ...] oldest first."""
    meta = {"sources": [], "queries": [], "tools": [], "fallback": False}
    if not api_key:
        return None, "no_api_key", meta
    lang = detect_language(event.text)
    system_prompt = build_system_prompt(
        cfg,
        contact_name=event.sender_name,
        lang=lang,
        now_text=now_context(cfg, now_ts),
    )
    messages = list(history or [])
    if not messages or messages[-1][1].strip() != (event.text or "").strip():
        messages.append(("user", event.text or ""))
    tools = build_tools(cfg, event.text)
    payload = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": build_contents(messages, lang=lang),
        "generationConfig": {
            "temperature": 0.6,
            "maxOutputTokens": 512,
            "thinkingConfig": {"thinkingLevel": "minimal"},
        },
    }
    if tools:
        payload["tools"] = tools
        meta["tools"] = [list(tool)[0] for tool in tools]

    url = "%s/models/%s:generateContent" % (GEMINI, model)
    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
    body = payload
    try:
        response = None
        for name, body in _shapes(payload):
            response = _post(url, headers, body, timeout)
            if response.status_code not in (400, 403):
                break
            log.warning("gemini %s (%s shape); retrying leaner", response.status_code, name)
            meta["fallback"] = True
    except Exception as exc:  # noqa: BLE001
        log.warning("gemini connect failed: %s", exc)
        return None, "connect", meta
    if response is None or response.status_code != 200:
        status = getattr(response, "status_code", "unknown")
        log.warning("gemini %s: %s", status, getattr(response, "text", "")[:300])
        return None, "status_%s" % status, meta
    if "tools" not in body:
        meta["tools"] = []
    try:
        data = response.json()
        parts = data["candidates"][0]["content"]["parts"]
        text = "".join(part.get("text", "") for part in parts)
    except (KeyError, IndexError, TypeError, ValueError):
        return None, "empty", meta
    meta.update(parse_grounding(data))
    reply = clean_reply(text, int(cfg.get("max_reply_chars") or 600))
    if not reply:
        return None, "empty", meta
    return reply, None, meta
