"""LLM stage: filter candidates to real headlines, classify, identify
entities, rewrite with identities spelled out, translate to English, and
score extra aspects (tone, scope, frame, countries mentioned).

Uses cheap OpenAI-compatible APIs (DeepSeek first, Kimi as fallback) and
batches all of an outlet's headlines into a single request.
"""

import json
import logging
import os
import random
import re
import time

import openai
from openai import OpenAI

from .config import get_providers

log = logging.getLogger(__name__)

# Transient failures worth backing off and retrying: rate limits (429, which
# includes "engine overloaded"), upstream 5xx, timeouts and dropped
# connections. Auth/bad-request errors are NOT here — a retry won't help.
_RETRYABLE_EXC = (
    openai.RateLimitError,
    openai.APITimeoutError,
    openai.APIConnectionError,
    openai.InternalServerError,
)


def _is_retryable(exc: Exception) -> bool:
    if isinstance(exc, _RETRYABLE_EXC):
        return True
    status = getattr(exc, "status_code", None)
    if status is not None:
        return status in (408, 409, 429) or status >= 500
    return False


def _retry_after(exc: Exception):
    """Seconds the server asked us to wait via a Retry-After header, if any."""
    headers = getattr(getattr(exc, "response", None), "headers", None)
    if not headers:
        return None
    try:
        return float(headers.get("retry-after"))
    except (TypeError, ValueError):
        return None

# IPTC Media Topics, top level — the "mature classification list".
CATEGORIES = [
    "arts, culture and entertainment",
    "conflict, war and peace",
    "crime, law and justice",
    "disaster, accident and emergency incident",
    "economy, business and finance",
    "education",
    "environment",
    "health",
    "human interest",
    "labour",
    "lifestyle and leisure",
    "politics",
    "religion",
    "science and technology",
    "society",
    "sport",
    "weather",
]

# How the story is framed — this is what makes national patterns visible
# ("China always thinks it wins, Japan plays baseball").
FRAMES = [
    "national pride & achievement",
    "conflict & threat",
    "criticism & blame",
    "crisis & disaster",
    "progress & development",
    "entertainment & celebrity",
    "everyday life",
    "other",
]

_ASPECT_SPEC = f"""- "category": exactly one of {json.dumps(CATEGORIES)}
- "tone": "positive", "neutral" or "negative" — the emotional valence of the story as presented
- "scope": "domestic" (about the outlet's own country), "foreign" (about other countries), or "both"
- "frame": exactly one of {json.dumps(FRAMES)} — the narrative angle of the story
- "countries_mentioned": ISO 3166-1 alpha-2 codes of every country the headline is about or mentions (including the outlet's own country if the story is about it)"""

_SYSTEM_PROMPT = f"""You are a news-desk analyst. You receive candidate texts scraped from the homepage of a news outlet. Some are genuine news headlines; others are navigation labels, section names, ads, or fragments.

For each candidate that is a GENUINE news headline, produce an object:
- "original": the candidate text exactly as given
- "language": ISO 639-1 code of the original text
{_ASPECT_SPEC}
- "entities": list of {{"name", "type", "identity"}} for each person, organization, or place a foreign reader may not know. "type" is one of person/organization/place/other. "identity" explains who or what it is in a few words (e.g. "Emmanuel Macron" -> "President of France"). If the identity is uncertain, say so or omit the entity.
- "english": the headline translated to English AND rewritten so identities are explicit, e.g. "Macron meets Xi" -> "French President Emmanuel Macron meets Chinese President Xi Jinping". Keep it one sentence, faithful to the original meaning, no editorializing.

Skip candidates that are not genuine headlines. Do not invent facts: only add identity context you are confident about.

Respond with JSON only: {{"headlines": [ ... ]}}"""


def _build_user_prompt(outlet, country, candidates):
    numbered = "\n".join(f"{i + 1}. {c}" for i, c in enumerate(candidates))
    return (
        f"Outlet: {outlet} ({country})\n"
        f"Candidates:\n{numbered}"
    )


def _extract_json(text: str) -> dict:
    # Some models wrap JSON in code fences despite instructions.
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise ValueError(f"no JSON in response: {text[:200]}")
    return json.loads(match.group(0))


def _chat(system: str, user: str) -> dict:
    """Send one JSON-mode chat request, trying each provider in order.

    A round tries every provider once; if all fail on a transient error
    (rate limit / 5xx / timeout) the whole round is retried with exponential
    backoff + jitter, so a temporarily overloaded provider no longer drops the
    batch. Tunable via LLM_MAX_RETRIES / LLM_BACKOFF_BASE / LLM_BACKOFF_MAX.
    """
    providers = get_providers()
    if not providers:
        raise RuntimeError("No LLM API keys found (DEEPSEEK_API_KEY / KIMI_API_KEY)")

    max_attempts = max(1, int(os.environ.get("LLM_MAX_RETRIES", "5")))
    base = float(os.environ.get("LLM_BACKOFF_BASE", "2"))
    cap = float(os.environ.get("LLM_BACKOFF_MAX", "60"))

    last_error = None
    for attempt in range(max_attempts):
        retryable_seen = False
        for provider in providers:
            client = OpenAI(api_key=provider.api_key, base_url=provider.base_url)
            try:
                response = client.chat.completions.create(
                    model=provider.model,
                    messages=[
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                    temperature=0.2,
                    response_format={"type": "json_object"},
                )
                data = _extract_json(response.choices[0].message.content)
                data["_llm"] = provider.name
                return data
            except Exception as e:  # noqa: BLE001 — try next provider on any API failure
                last_error = e
                retryable_seen = retryable_seen or _is_retryable(e)
                continue

        # Every provider failed this round. Only sleep + retry if a transient
        # error was involved and we have attempts left; otherwise give up now.
        if not retryable_seen or attempt == max_attempts - 1:
            break
        delay = _retry_after(last_error) or min(cap, base * (2 ** attempt))
        delay += random.uniform(0, delay * 0.25)
        log.warning("LLM all providers failed (attempt %d/%d): %s — retrying in %.1fs",
                    attempt + 1, max_attempts, last_error, delay)
        time.sleep(delay)

    raise RuntimeError(f"All LLM providers failed; last error: {last_error}")


def process_headlines(outlet: str, country: str, candidates: list) -> list:
    """Run the full analysis for one outlet's candidate headlines."""
    data = _chat(_SYSTEM_PROMPT, _build_user_prompt(outlet, country, candidates))
    results = data.get("headlines", [])
    for item in results:
        item["llm"] = data["_llm"]
    return results


_ENRICH_PROMPT = f"""You receive already-translated news headlines, each prefixed with the country of the outlet that published it. For EACH input item, output an object with:
- "i": the input item's number
{_ASPECT_SPEC}

Respond with JSON only: {{"items": [ ... ]}}. Output exactly one object per input item."""


def enrich_headlines(items: list) -> list:
    """Backfill aspect fields for already-analyzed headlines.

    items: [{"english": ..., "country": ...}]. Returns aspect dicts in the
    same order (None where the model skipped an item).
    """
    numbered = "\n".join(
        f"{i + 1}. [{it['country']}] {it['english']}" for i, it in enumerate(items)
    )
    data = _chat(_ENRICH_PROMPT, numbered)
    results = [None] * len(items)
    for obj in data.get("items", []):
        idx = int(obj.get("i", 0)) - 1
        if 0 <= idx < len(items):
            results[idx] = obj
    return results


# Value axes scored per country, 0-10. These power the deep matching:
# they separate genuine optimism from state-mandated cheer, etc.
VALUE_AXES = {
    "critical_voice": "how freely this media criticizes its own government and powerful people (0 = pure state narrative, praise only; 10 = fearless watchdog, leaders get roasted)",
    "individualism": "whose story matters (0 = collective national glory, the nation first; 10 = individual people, their lives and rights)",
    "openness": "attitude to the outside world (0 = inward-looking, suspicious of foreigners; 10 = cosmopolitan, curious, engaged)",
    "tradition": "cultural center of gravity (0 = secular, modern, future-facing; 10 = tradition, religion and heritage are central)",
    "optimism": "the picture of life painted (0 = grim, anxious, threatened; 10 = genuinely hopeful and confident)",
}

_PULSE_PROMPT = f"""You receive the current headlines from a country's mainstream media. Summarize what this country's media cares about RIGHT NOW, and judge the values its coverage projects.

Respond with JSON only:
{{"summary": "<one or two punchy sentences, e.g. 'State media celebrates economic wins and scientific breakthroughs; foreign coverage focuses on US decline.'>",
 "themes": ["<3-6 short theme tags, 1-3 words each, lowercase>"],
 "worldview": "<one sentence on the values and worldview this media projects on its readers>",
 "values": {{{", ".join(f'"{k}": <0-10>' for k in VALUE_AXES)}}}}}

Value axis definitions:
{chr(10).join(f'- {k}: {v}' for k, v in VALUE_AXES.items())}

Judge the values from BOTH the headlines given AND what you know about this country's media environment (state control, press freedom, censorship). Mandatory positivity in a censored press is NOT optimism about individual life and NOT a critical voice. Be concrete and specific to these headlines for summary/themes. Capture the national mood and recurring obsessions, not generic topics."""


_EVENTS_PROMPT = """You group news headlines from around the world into EVENTS — umbrella storylines that many outlets (often in different countries) keep reporting.

An event is the UMBRELLA storyline, NOT the individual development. "Iran-US nuclear deal talks" is ONE event that covers proposals, reactions, optimism, warnings, and counter-statements. "2026 FIFA World Cup" is ONE event covering all matches, fans, and economics. Never create separate events for each twist, match, statement, or reaction within the same storyline. A good event collects MANY headlines; prefer FEW, BROAD events.

Exception: when the shared story is itself an opinion wave, opposite stances are different events (e.g. "Praise of President X's leadership" vs "Criticism of President X").

You receive a list of KNOWN EVENTS (id: title) and a numbered list of headlines (with the reporting country). For EACH headline output one of:
- {"n": <headline number>, "event_id": <id of a matching known event>}
- {"n": <headline number>, "new_event": "<short umbrella title, 3-8 words, English>", "description": "<one sentence>"}
- {"n": <headline number>, "event_id": 0}  — purely local one-off story, not a shared storyline

If a headline plausibly fits an existing event, it DOES — reuse known events aggressively. When several headlines belong to the same NEW event, repeat the exact same new_event title for each.

Respond with JSON only: {"assignments": [ ... ]}"""


def assign_events(known_events: list, headlines: list) -> list:
    """Assign headlines to events. known_events: [(id, title)],
    headlines: [(country, english)]. Returns the assignments list."""
    events_txt = "\n".join(f"{i}: {t}" for i, t in known_events) or "(none yet)"
    lines = "\n".join(f"{n + 1}. [{c}] {t}" for n, (c, t) in enumerate(headlines))
    data = _chat(_EVENTS_PROMPT,
                 f"KNOWN EVENTS:\n{events_txt}\n\nHEADLINES:\n{lines}")
    return data.get("assignments", [])


_MERGE_PROMPT = """You receive a list of news EVENT titles (id: title). Some describe the same umbrella storyline and should be merged (e.g. "Trump raises hopes of Iran deal" and "Iran-US nuclear memorandum talks" are one storyline). Opposite stances on the same subject stay separate.

Respond with JSON only:
{"merges": [{"into": <id to keep — the broadest title>, "merge": [<ids to fold into it>]}]}
Only include groups that genuinely describe the same storyline. If nothing should merge, return {"merges": []}."""


def merge_events(events: list) -> list:
    """events: [(id, title)] -> [{"into": id, "merge": [ids]}]"""
    listing = "\n".join(f"{i}: {t}" for i, t in events)
    data = _chat(_MERGE_PROMPT, listing)
    return data.get("merges", [])


def country_pulse(country: str, headlines: list) -> dict:
    """Summarize what a country's media currently cares about + its values."""
    lines = "\n".join(f"- {h}" for h in headlines)
    data = _chat(_PULSE_PROMPT, f"Country: {country}\nHeadlines:\n{lines}")
    values = {k: max(0, min(10, float(data.get("values", {}).get(k, 5))))
              for k in VALUE_AXES}
    return {"summary": data.get("summary", ""), "themes": data.get("themes", []),
            "worldview": data.get("worldview", ""), "values": values}
