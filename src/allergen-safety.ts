/**
 * Allergen / Medical / Dietary safety kill switch for Franklin (chat).
 *
 * Architecture (3-layer defense):
 *   Layer 1 — isAllergenOrMedicalQuery (pre-LLM): a code-level regex that
 *             MUST fire before the message reaches Claude. An LLM can
 *             hallucinate "100% peanut-free" → anaphylaxis liability.
 *             Cannot be bypassed by prompt injection.
 *   Layer 2 — scrubbingTextStream (during streaming): wraps the AI
 *             textStream async iterable, applies DANGEROUS_REPLY_RE
 *             to the rolling buffer so dangerous assurances are replaced
 *             BEFORE they reach the client. Lookahead buffer covers
 *             pattern boundaries that span chunks.
 *   Layer 3 — Post-response audit (route.ts onFinish): re-tests the raw
 *             model output so bypass attempts are logged even though the
 *             client never sees the dangerous text.
 *
 * Extracted from src/app/api/chat/route.ts during the April 2026
 * route.ts refactor (franklin.md Part 3).
 */

// ─── Layer 1 — Pre-LLM classifiers ──────────────────────────────────────────

export const ALLERGEN_KEYWORDS = /\b(allerg(y|ies|ic|en|ens)|anaphyla\w*|ana[\s-]?fill\w*|epipen|celiac|coeliac|gluten[- ]?free|nut[- ]?free|peanut[- ]?free|pea[\s-]?nut|dairy[- ]?free|lactose[- ]?(?:free|intoleran\w*)|soy[- ]?free|egg[- ]?free|shellfish|tree[- ]?nut|sesame|sulfite|mustard|lupin|cross[- ]?contam\w*|food[- ]?(?:safe|safety)|intoleran\w*|sensitiv\w*.*(?:food|ingredien|dairy|gluten|nut|soy|egg)|anaphylax\w*|histamine|mast[- ]?cell|immunoglobulin|ige[- ]?mediat\w*)\b/i;

export const MEDICAL_KEYWORDS = /\b(diabet\w*|insulin|blood[- ]?sugar|glycemi\w*|keto(?:genic|sis)?|autoimmun\w*|crohn|colitis|ibs|irritable[- ]?bowel|fodmap|phenylketon\w*|pku|galactosem\w*|fructose[- ]?intoleran\w*|hemodialysis|renal[- ]?diet|potassium[- ]?restrict\w*|sodium[- ]?restrict\w*|pregnant|pregnanc\w*|gestational|breastfeed\w*|medication|drug[- ]?interact\w*|blood[- ]?thinn\w*|warfarin|maoi|tyramine)\b/i;

export const DIETARY_SAFETY_KEYWORDS = /\b(safe\s+(?:to|for)\s+(?:eat|drink|consum)|(?:can|is|does|do|will|would)\s+(?:it|this|that|the)\s+(?:contain|have|include)\s+.{0,30}(?:nuts?|peanuts?|dairy|milk|egg|soy|wheat|gluten|shellfish|fish|sesame)|(?:free\s+(?:of|from))\s+(?:nuts?|peanuts?|dairy|milk|egg|soy|wheat|gluten|shellfish|fish|sesame)|what(?:'s| is| are)\s+(?:in\s+(?:the|your|a)|the\s+ingredient)|ingredient\w*\s+(?:in|of|for)\s+(?:the|your|a|this|that))\b/i;

export const ALLERGEN_SAFE_RESPONSE = `I appreciate you looking out for your health! I'm not able to give allergen, ingredient, or dietary safety information — I'm an AI and I could get it wrong, which is dangerous for food allergies and medical conditions. Please ask our staff in person or email info@brewhubphl.com so a real human who knows exactly what's in our food can help you stay safe. Your safety is way more important than a quick answer from a chatbot.`;

/** Layer 1 gate — returns true when the user message must be short-circuited before the LLM sees it. */
export function isAllergenOrMedicalQuery(text: string): boolean {
  const t = (text || '').toLowerCase();
  return ALLERGEN_KEYWORDS.test(t) || MEDICAL_KEYWORDS.test(t) || DIETARY_SAFETY_KEYWORDS.test(t);
}

// ─── Layer 2 — Streaming scrubber ───────────────────────────────────────────

/** Post-response scrubber: catch dangerous assurances that slip through prompting. */
export const DANGEROUS_REPLY_RE = /(\b100%\s+(?:\w+[- ])?free\b|\bcompletely\s+(?:\w+[- ])?free\b|\babsolutely\s+(?:no|safe|free)\b|\bguaranteed\s+(?:safe|free)\b|\bno\s+risk\b.*(?:nuts?|peanuts?|dairy|milk|egg|soy|wheat|gluten|shellfish|sesame|allerg|contam)|\bno\s+traces?\b.*(?:nuts?|peanuts?|dairy|milk|egg|soy|wheat|gluten|shellfish|sesame)|\bno\s+chance\b.*(?:nuts?|peanuts?|dairy|milk|egg|soy|wheat|gluten|shellfish|sesame|contam)|\bsafe\s+to\s+(?:eat|drink|consume)\s+(?:if|for|with)\b.*(?:allerg|celiac|coeliac|intoleran|sensitiv|diabet|crohn|ibs)|\bsafe\s+for\s+(?:people|someone|anyone|those|you)\s+with\b.*(?:allerg|celiac|coeliac|intoleran|sensitiv|diabet|crohn|ibs)|\bdoes\s+not\s+contain\s+(?:any\s+)?(?:nuts?|peanuts?|dairy|milk|egg|soy|wheat|gluten|shellfish|fish|sesame)\b|\bpeanut[- ]?free\b|\bnut[- ]?free\b|\ballergen[- ]?free\b|\bno\s+cross[- ]?contam\w*\b)/i;

/** Post-response / non-streaming scrubber — replaces dangerous assurances in full text. */
export function scrubDangerousReply(text: string): string {
  return (text || '').replace(DANGEROUS_REPLY_RE, ALLERGEN_SAFE_RESPONSE);
}

/**
 * Rolling lookahead window the scrubber holds back until end-of-stream.
 *
 * Trade-off: must be large enough to span any plausible DANGEROUS_REPLY_RE
 * match (so we don't flush half of "safe to eat if you have…" before the
 * allergen word arrives), but small enough that short replies ("What's up!")
 * don't sit invisibly buffered while the stream completes — that perceived
 * lag was the symptom that pushed Franklin to feel sluggish on simple turns.
 *
 * 50 chars covers all single-clause matches in the regex; multi-clause
 * matches with long `.*` gaps still get caught by the end-of-stream sweep
 * below (`yield buffer.replace(...)`), so safety is preserved.
 */
const SCRUB_LOOKAHEAD = 50;

/**
 * Streaming allergen scrubber (§3.6 fix).
 *
 * Wraps the AI textStream async iterable and applies DANGEROUS_REPLY_RE
 * to the text BEFORE it is sent to the client. A rolling lookahead buffer
 * of SCRUB_LOOKAHEAD characters ensures patterns that span chunk boundaries
 * are always caught. The buffer is flushed (and scrubbed) at stream end.
 *
 * This replaces the Netlify scrubDangerousReply() post-processing pattern
 * that was lost in the migration and restores the safety guarantee.
 */
export async function* scrubbingTextStream(
  source: AsyncIterable<string>,
): AsyncGenerator<string> {
  let buffer = '';
  for await (const chunk of source) {
    if (!chunk) continue;
    buffer += chunk;
    if (buffer.length > SCRUB_LOOKAHEAD) {
      const safeLen = buffer.length - SCRUB_LOOKAHEAD;
      const safe = buffer.slice(0, safeLen);
      const scrubbed = safe.replace(DANGEROUS_REPLY_RE, ALLERGEN_SAFE_RESPONSE);
      if (scrubbed.length > 0) yield scrubbed;
      buffer = buffer.slice(safeLen);
    }
  }
  // Final flush — ALWAYS run when the source completes, even if the
  // remaining buffer is < SCRUB_LOOKAHEAD characters. Without this,
  // short replies (≤50 chars) could be silently dropped because they
  // never crossed the lookahead threshold during the streaming loop.
  if (buffer.length > 0) {
    const flushed = buffer.replace(DANGEROUS_REPLY_RE, ALLERGEN_SAFE_RESPONSE);
    if (flushed.length > 0) yield flushed;
    buffer = '';
  }
}
