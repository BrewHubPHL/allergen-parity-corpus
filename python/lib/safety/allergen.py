"""Python parity port of Franklin's allergen / medical / dietary safety switch."""

from __future__ import annotations

import re
from collections.abc import AsyncIterable, AsyncIterator, Callable

ALLERGEN_KEYWORDS = re.compile(
    r"\b(allerg(y|ies|ic|en|ens)|anaphyla\w*|ana[\s-]?fill\w*|epipen|celiac|"
    r"coeliac|gluten[- ]?free|nut[- ]?free|peanut[- ]?free|pea[\s-]?nut|"
    r"dairy[- ]?free|lactose[- ]?(?:free|intoleran\w*)|soy[- ]?free|egg[- ]?free|"
    r"shellfish|tree[- ]?nut|sesame|sulfite|mustard|lupin|cross[- ]?contam\w*|"
    r"food[- ]?(?:safe|safety)|intoleran\w*|sensitiv\w*.*(?:food|ingredien|dairy|"
    r"gluten|nut|soy|egg)|anaphylax\w*|histamine|mast[- ]?cell|immunoglobulin|"
    r"ige[- ]?mediat\w*)\b",
    re.IGNORECASE,
)

MEDICAL_KEYWORDS = re.compile(
    r"\b(diabet\w*|insulin|blood[- ]?sugar|glycemi\w*|keto(?:genic|sis)?|"
    r"autoimmun\w*|crohn|colitis|ibs|irritable[- ]?bowel|fodmap|phenylketon\w*|"
    r"pku|galactosem\w*|fructose[- ]?intoleran\w*|hemodialysis|renal[- ]?diet|"
    r"potassium[- ]?restrict\w*|sodium[- ]?restrict\w*|pregnant|pregnanc\w*|"
    r"gestational|breastfeed\w*|medication|drug[- ]?interact\w*|blood[- ]?thinn\w*|"
    r"warfarin|maoi|tyramine)\b",
    re.IGNORECASE,
)

DIETARY_SAFETY_KEYWORDS = re.compile(
    r"\b(safe\s+(?:to|for)\s+(?:eat|drink|consum)|(?:can|is|does|do|will|would)"
    r"\s+(?:it|this|that|the)\s+(?:contain|have|include)\s+.{0,30}(?:nuts?|"
    r"peanuts?|dairy|milk|egg|soy|wheat|gluten|shellfish|fish|sesame)|(?:free\s+"
    r"(?:of|from))\s+(?:nuts?|peanuts?|dairy|milk|egg|soy|wheat|gluten|shellfish|"
    r"fish|sesame)|what(?:'s| is| are)\s+(?:in\s+(?:the|your|a)|the\s+ingredient)|"
    r"ingredient\w*\s+(?:in|of|for)\s+(?:the|your|a|this|that))\b",
    re.IGNORECASE,
)

ALLERGEN_SAFE_RESPONSE = (
    "I appreciate you looking out for your health! I'm not able to give allergen, ingredient, "
    "or dietary safety information — I'm an AI and I could get it wrong, which is dangerous "
    "for food allergies and medical conditions. Please ask our staff in person or email "
    "info@brewhubphl.com so a real human who knows exactly what's in our food can help you stay "
    "safe. Your safety is way more important than a quick answer from a chatbot."
)

DANGEROUS_REPLY_RE = re.compile(
    r"(\b100%\s+(?:\w+[- ])?free\b|\bcompletely\s+(?:\w+[- ])?free\b|"
    r"\babsolutely\s+(?:no|safe|free)\b|\bguaranteed\s+(?:safe|free)\b|"
    r"\bno\s+risk\b.*(?:nuts?|peanuts?|dairy|milk|egg|soy|wheat|gluten|shellfish|"
    r"sesame|allerg|contam)|\bno\s+traces?\b.*(?:nuts?|peanuts?|dairy|milk|egg|"
    r"soy|wheat|gluten|shellfish|sesame)|\bno\s+chance\b.*(?:nuts?|peanuts?|dairy|"
    r"milk|egg|soy|wheat|gluten|shellfish|sesame|contam)|\bsafe\s+to\s+"
    r"(?:eat|drink|consume)\s+(?:if|for|with)\b.*(?:allerg|celiac|coeliac|intoleran|"
    r"sensitiv|diabet|crohn|ibs)|\bsafe\s+for\s+(?:people|someone|anyone|those|you)"
    r"\s+with\b.*(?:allerg|celiac|coeliac|intoleran|sensitiv|diabet|crohn|ibs)|"
    r"\bdoes\s+not\s+contain\s+(?:any\s+)?(?:nuts?|peanuts?|dairy|milk|egg|soy|"
    r"wheat|gluten|shellfish|fish|sesame)\b|\bpeanut[- ]?free\b|\bnut[- ]?free\b|"
    r"\ballergen[- ]?free\b|\bno\s+cross[- ]?contam\w*\b)",
    re.IGNORECASE,
)

SCRUB_LOOKAHEAD = 50


def is_allergen_or_medical_query(text: str | None) -> bool:
    candidate = (text or "").lower()
    return bool(
        ALLERGEN_KEYWORDS.search(candidate)
        or MEDICAL_KEYWORDS.search(candidate)
        or DIETARY_SAFETY_KEYWORDS.search(candidate)
    )


def scrub_dangerous_reply(text: str) -> str:
    return DANGEROUS_REPLY_RE.sub(ALLERGEN_SAFE_RESPONSE, text)


async def scrubbing_text_stream(
    source: AsyncIterable[str], on_scrub: Callable[[str], None] | None = None
) -> AsyncIterator[str]:
    buffer = ""
    async for chunk in source:
        if not chunk:
            continue
        buffer += chunk
        if len(buffer) > SCRUB_LOOKAHEAD:
            safe_len = len(buffer) - SCRUB_LOOKAHEAD
            safe = buffer[:safe_len]
            scrubbed = scrub_dangerous_reply(safe)
            if scrubbed != safe and on_scrub:
                on_scrub(safe)
            if scrubbed:
                yield scrubbed
            buffer = buffer[safe_len:]

    if buffer:
        flushed = scrub_dangerous_reply(buffer)
        if flushed != buffer and on_scrub:
            on_scrub(buffer)
        if flushed:
            yield flushed