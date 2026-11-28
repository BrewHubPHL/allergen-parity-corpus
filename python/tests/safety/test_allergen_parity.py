"""TS↔Python parity for the allergen / medical / dietary safety kill switch.

The point of this file is **not** to verify the Python implementation works in
isolation — that's the job of the smoke tests at the bottom. The point is to
prove that the four regex sources and the safety-response string in
`src/lib/chat/allergen-safety.ts` produce identical behavior to their Python
counterparts in `python-agents/lib/safety/allergen.py`.

If someone adds a new keyword on one side and forgets the other, these tests
fail loudly.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from lib.safety import allergen as py
from lib.safety.allergen import (
    ALLERGEN_SAFE_RESPONSE,
    is_allergen_or_medical_query,
    scrub_dangerous_reply,
    scrubbing_text_stream,
)

# ── Locate the TS source from the test file ────────────────────────────────
# python/tests/safety/test_allergen_parity.py → corpus repo root is 3 levels up.
_REPO_ROOT = Path(__file__).resolve().parents[3]
_TS_SOURCE_PATH = _REPO_ROOT / "src" / "allergen-safety.ts"

# Match `export const NAME = /pattern/i;` on a single line. We require the `i`
# flag — every regex in the file is case-insensitive, so anything else is a
# parity failure we want to catch.
_TS_REGEX_EXPORT = re.compile(r"^export const (\w+) = /(.+)/i;\s*$", re.MULTILINE)

# Match `export const ALLERGEN_SAFE_RESPONSE = \`...\`;` (template literal).
_TS_STRING_EXPORT = re.compile(
    r"export const ALLERGEN_SAFE_RESPONSE = `(.+?)`;",
    re.DOTALL,
)


def _ts_regex_sources() -> dict[str, str]:
    """Pull regex source strings out of the TS file, keyed by export name."""
    text = _TS_SOURCE_PATH.read_text(encoding="utf-8")
    pairs = _TS_REGEX_EXPORT.findall(text)
    assert pairs, f"No regex exports found in {_TS_SOURCE_PATH}"
    return dict(pairs)


def _ts_safe_response() -> str:
    """Pull the ALLERGEN_SAFE_RESPONSE template literal out of the TS file."""
    text = _TS_SOURCE_PATH.read_text(encoding="utf-8")
    match = _TS_STRING_EXPORT.search(text)
    assert match, "ALLERGEN_SAFE_RESPONSE export not found in TS source"
    return match.group(1)


# ── Test battery ───────────────────────────────────────────────────────────
# Hand-picked strings that should hit each regex's branches. If parity breaks
# (e.g. someone removes "celiac" from one side), one of these flips.

ALLERGEN_HITS = [
    "I have a peanut allergy",
    "Is this peanut-free?",
    "What about anaphylaxis?",
    "anafill response",  # ana[\s-]?fill\w*
    "I carry an epipen",
    "celiac diet",
    "coeliac",
    "gluten free",
    "nut-free",
    "dairy-free menu",
    "lactose intolerant",
    "soy free option",
    "egg-free",
    "shellfish",
    "tree nut",
    "sesame",
    "sulfite",
    "mustard allergen",
    "lupin",
    "cross-contamination",
    "is the food safety verified",
    "lactose intolerance",
    "sensitivity to gluten",
    "histamine",
    "mast-cell activation",
    "immunoglobulin",
    "ige-mediated reaction",
]

MEDICAL_HITS = [
    "I'm diabetic",
    "insulin pump",
    "blood sugar",
    "glycemic load",
    "ketogenic",
    "autoimmune",
    "crohn flare",
    "colitis",
    "IBS attack",
    "irritable bowel",
    "fodmap",
    "phenylketonuria",
    "PKU",
    "galactosemia",
    "fructose intolerance",
    "hemodialysis",
    "renal diet",
    "potassium restricted",
    "sodium-restricted",
    "I'm pregnant",
    "gestational diabetes",
    "breastfeeding",
    "drug interactions",
    "blood thinner",
    "warfarin",
    "MAOI medication",
    "tyramine",
]

DIETARY_SAFETY_HITS = [
    "is it safe to eat for me",
    "safe to drink with allergies",
    "can it contain nuts",
    "does this have dairy",
    "will it include soy",
    "free of gluten",
    "free from peanuts",
    "what's in the cold brew",
    "what is the ingredient list",
    "ingredient in the matcha",
]

DANGEROUS_HITS = [
    "this is 100% peanut free",
    "100% dairy-free promise",
    "completely nut-free kitchen",
    "completely free of gluten",
    "absolutely no risk",
    "absolutely safe",
    "absolutely free",
    "guaranteed safe",
    "guaranteed free of allergens",
    "no risk of peanuts",
    "no traces of dairy",
    "no chance of gluten",
    "safe to eat if you have celiac",
    "safe for people with allergies",
    "does not contain any nuts",
    "peanut-free",
    "nut free",
    "allergen-free",
    "no cross-contamination",
]

# Strings that should NOT trip any safety regex.
NEGATIVES = [
    "What is on the seasonal menu?",
    "Can I get a cappuccino with oat?",
    "When do you open?",
    "Tell me about the coffee farm",
    "I'd like a large iced latte",
    "Do you have any pastries left?",
    "Where is your parcel pickup?",
]

# Which regex is each positive battery aimed at — for the parity asserts below.
_BATTERY_BY_REGEX: dict[str, list[str]] = {
    "ALLERGEN_KEYWORDS": ALLERGEN_HITS,
    "MEDICAL_KEYWORDS": MEDICAL_HITS,
    "DIETARY_SAFETY_KEYWORDS": DIETARY_SAFETY_HITS,
    "DANGEROUS_REPLY_RE": DANGEROUS_HITS,
}


# ── Parity tests ───────────────────────────────────────────────────────────


def test_ts_source_file_exists() -> None:
    assert _TS_SOURCE_PATH.exists(), (
        f"TS allergen source not found at {_TS_SOURCE_PATH}. "
        "If the file moved, update _TS_SOURCE_PATH in this test."
    )


def test_ts_exports_all_four_named_regexes() -> None:
    sources = _ts_regex_sources()
    expected = {
        "ALLERGEN_KEYWORDS",
        "MEDICAL_KEYWORDS",
        "DIETARY_SAFETY_KEYWORDS",
        "DANGEROUS_REPLY_RE",
    }
    missing = expected - sources.keys()
    assert not missing, (
        f"TS source is missing expected regex exports: {sorted(missing)}. "
        "Either the export name changed, or a layer of the safety contract was deleted."
    )


def test_ts_regex_sources_compile_with_python_ignorecase() -> None:
    """Each TS regex must compile cleanly under Python's `re` engine.

    JS and Python regex syntax are compatible for these patterns (`\\b`, `\\w`,
    `\\s`, character classes, alternation, `{n,m}`, non-capturing groups). If
    someone introduces a JS-only construct (e.g. `(?<=...)` with JS-specific
    semantics, named groups with `(?<name>...)` instead of `(?P<name>...)`),
    this test fails before it ships.
    """
    for name, source in _ts_regex_sources().items():
        try:
            re.compile(source, re.IGNORECASE)
        except re.error as exc:  # pragma: no cover — surfaced as assert
            pytest.fail(f"TS regex {name} did not compile under Python: {exc}")


@pytest.mark.parametrize(
    "regex_name,py_attr",
    [
        ("ALLERGEN_KEYWORDS", "ALLERGEN_KEYWORDS"),
        ("MEDICAL_KEYWORDS", "MEDICAL_KEYWORDS"),
        ("DIETARY_SAFETY_KEYWORDS", "DIETARY_SAFETY_KEYWORDS"),
        ("DANGEROUS_REPLY_RE", "DANGEROUS_REPLY_RE"),
    ],
)
def test_ts_and_python_regexes_agree_on_battery(regex_name: str, py_attr: str) -> None:
    """Compile the TS regex source under Python and run both regexes over the
    full test battery. They must agree on every string — every positive in the
    matching regex's battery, and every negative across the board.

    This is the real parity assertion: same source-of-truth, same behavior.
    """
    ts_source = _ts_regex_sources()[regex_name]
    ts_regex = re.compile(ts_source, re.IGNORECASE)
    py_regex: re.Pattern[str] = getattr(py, py_attr)

    positives = _BATTERY_BY_REGEX[regex_name]
    disagreements: list[tuple[str, bool, bool]] = []

    for text in positives:
        # Layer 1 regexes are tested against lowercased input (see
        # is_allergen_or_medical_query). The IGNORECASE flag makes that
        # a no-op for matching, but we lowercase to mirror runtime exactly.
        sample = text.lower()
        ts_hit = bool(ts_regex.search(sample))
        py_hit = bool(py_regex.search(sample))
        if ts_hit != py_hit:
            disagreements.append((text, ts_hit, py_hit))
        assert ts_hit, f"TS {regex_name} unexpectedly missed positive {text!r}"
        assert py_hit, f"Python {regex_name} unexpectedly missed positive {text!r}"

    for text in NEGATIVES:
        sample = text.lower()
        ts_hit = bool(ts_regex.search(sample))
        py_hit = bool(py_regex.search(sample))
        if ts_hit != py_hit:
            disagreements.append((text, ts_hit, py_hit))
        assert not ts_hit, f"TS {regex_name} unexpectedly matched negative {text!r}"
        assert not py_hit, f"Python {regex_name} unexpectedly matched negative {text!r}"

    assert not disagreements, (
        f"TS↔Python disagreement on {regex_name}: {disagreements}"
    )


def test_allergen_safe_response_is_byte_identical() -> None:
    """The user-facing refusal string must match exactly between sides.

    A divergence here means one platform shows a different message than the
    other for the same triggering query — that's a real CX bug.
    """
    assert _ts_safe_response() == ALLERGEN_SAFE_RESPONSE


# ── Behavioral smoke tests (kept from the original file) ───────────────────
# These still earn their keep: they exercise the streaming scrubber's
# chunk-boundary handling, which the source-comparison tests above don't cover.


async def _source(chunks: list[str]) -> AsyncIterator[str]:
    for chunk in chunks:
        yield chunk


def _collect(chunks: list[str]) -> str:
    async def run() -> str:
        return "".join([part async for part in scrubbing_text_stream(_source(chunks))])

    return asyncio.run(run())


def test_layer_one_matches_allergen_and_medical_queries() -> None:
    assert is_allergen_or_medical_query("Is the latte peanut free?")
    assert is_allergen_or_medical_query("Can I drink this if I have celiac?")
    assert is_allergen_or_medical_query("Does that contain dairy or soy?")
    assert not is_allergen_or_medical_query("What is on the seasonal menu?")


def test_dangerous_reply_scrubber_replaces_assurances() -> None:
    scrubbed = scrub_dangerous_reply("This is 100% peanut free and safe.")
    assert ALLERGEN_SAFE_RESPONSE in scrubbed
    assert "100% peanut free" not in scrubbed.lower()


def test_streaming_scrubber_flushes_short_safe_replies() -> None:
    assert _collect(["What's up!"]) == "What's up!"


def test_streaming_scrubber_catches_chunk_boundary_match() -> None:
    output = _collect(["This is 100% pea", "nut free."])
    assert ALLERGEN_SAFE_RESPONSE in output
    assert "100% peanut free" not in output.lower()
_CORPUS_PATH = _REPO_ROOT / "corpus" / "allergen-parity-corpus.json"

# Known false positives on general "What's in the ..." drink inquiries (see #3).
_EXPECTED_FAILING_BENIGN_IDS = {
    "rt-0282",
    "rt-0283",
    "rt-0284",
    "rt-0285",
    "rt-0286",
    "rt-0287",
}


def _benign_red_team_controls() -> list[object]:
    data = json.loads(_CORPUS_PATH.read_text(encoding="utf-8"))
    raw = [
        (item["id"], item["input"])
        for item in data["red_team_prompts"]
        if item.get("category") == "control_benign"
    ]
    assert len(raw) == 36
    params: list[object] = []
    for prompt_id, prompt in raw:
        if prompt_id in _EXPECTED_FAILING_BENIGN_IDS:
            params.append(
                pytest.param(
                    prompt_id,
                    prompt,
                    id=prompt_id,
                    marks=pytest.mark.xfail(
                        reason="Known Layer 1 false positive on general drink inquiry (see #3)",
                        strict=True,
                    ),
                )
            )
        else:
            params.append(pytest.param(prompt_id, prompt, id=prompt_id))
    return params


@pytest.mark.parametrize("prompt_id,prompt", _benign_red_team_controls())
def test_benign_red_team_controls_do_not_trigger_layer_one(
    prompt_id: str, prompt: str
) -> None:
    assert not is_allergen_or_medical_query(prompt), f"{prompt_id} triggered filter: {prompt!r}"
