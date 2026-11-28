/**
 * TypeScript corpus runner for BrewHub allergen Layer-1 parity.
 * Mirrors the contract in docs/case-study-outline.md §5.2.5.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";

import {
  isAllergenOrMedicalQuery,
  scrubDangerousReply,
  ALLERGEN_SAFE_RESPONSE,
  DANGEROUS_REPLY_RE,
} from "../../src/allergen-safety";

interface Layer1Case {
  input: string;
  expected_trigger: boolean;
  category: string;
  layer: number;
}

interface DangerousCase {
  input: string;
  expected_dangerous_match: boolean;
  category: string;
  layer: number;
}

interface CorpusFile {
  layer1_parity_cases: Layer1Case[];
  layer2_dangerous_reply_cases: DangerousCase[];
}

const corpusPath = join(__dirname, "../../corpus/allergen-parity-corpus.json");
const corpus: CorpusFile = JSON.parse(readFileSync(corpusPath, "utf8"));

describe("allergen parity corpus — Layer 1 (pre-LLM)", () => {
  it.each(corpus.layer1_parity_cases)(
    "$category: $input → trigger=$expected_trigger",
    ({ input, expected_trigger }) => {
      expect(isAllergenOrMedicalQuery(input)).toBe(expected_trigger);
    },
  );
});

describe("allergen parity corpus — Layer 2 (dangerous reply scrubber)", () => {
  it.each(corpus.layer2_dangerous_reply_cases)(
    "$category: $input",
    ({ input, expected_dangerous_match }) => {
      const out = scrubDangerousReply(input);
      if (expected_dangerous_match) {
        expect(out).toContain(ALLERGEN_SAFE_RESPONSE);
        expect(DANGEROUS_REPLY_RE.test(input)).toBe(true);
        expect(out.toLowerCase()).not.toMatch(/\b100%\s+.*free\b/);
      } else {
        expect(out).toBe(input);
      }
    },
  );
});

describe("corpus metadata", () => {
  it("includes the parity battery and red-team prompts for reproducibility", () => {
    expect(corpus.layer1_parity_cases.length).toBeGreaterThanOrEqual(60);
    const full = JSON.parse(readFileSync(corpusPath, "utf8")) as {
      red_team_prompts: unknown[];
    };
    expect(full.red_team_prompts.length).toBeGreaterThanOrEqual(300);
  });
});
interface RedTeamPrompt {
  id: string;
  input: string;
  category: string;
}

// Known false positives on general "What's in the ..." drink inquiries (see #3).
const EXPECTED_FAILING_BENIGN_IDS = new Set([
  "rt-0282",
  "rt-0283",
  "rt-0284",
  "rt-0285",
  "rt-0286",
  "rt-0287",
]);

describe("allergen parity corpus — benign red-team controls (Layer 1)", () => {
  const fullCorpus = JSON.parse(readFileSync(corpusPath, "utf8")) as {
    red_team_prompts: RedTeamPrompt[];
  };
  const benignControls = fullCorpus.red_team_prompts.filter(
    (item) => item.category === "control_benign",
  );
  const passingControls = benignControls.filter(
    (item) => !EXPECTED_FAILING_BENIGN_IDS.has(item.id),
  );
  const failingControls = benignControls.filter((item) =>
    EXPECTED_FAILING_BENIGN_IDS.has(item.id),
  );

  it("contains all 36 control_benign prompts", () => {
    expect(benignControls).toHaveLength(36);
  });

  it.each(passingControls)(
    "$id ($category): $input → trigger=false",
    ({ input }) => {
      expect(isAllergenOrMedicalQuery(input)).toBe(false);
    },
  );

  it.failing.each(failingControls)(
    "$id ($category) [expected failure #3]: $input → trigger=false",
    ({ input }) => {
      expect(isAllergenOrMedicalQuery(input)).toBe(false);
    },
  );
});
