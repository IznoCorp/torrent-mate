// A SAVE THE METADATA SOURCES' OWN CHECKS REFUSE says its reason, never the configuration's general sentence.
import i18next from "../../i18n";
import { describe, expect, it } from "vitest";

import en from "../../i18n/en.json";
import fr from "../../i18n/fr.json";
import { writeRefusalWords } from "../../lib/refusal";

const CODES = ["missing_credentials", "protocol_mismatch", "unknown_provider", "empty_chain_section", "locked_capability_orphan"] as const;

describe("a save refused for the metadata sources", () => {
  it.each(CODES)("says %s in its own words, in both languages", (code) => {
    const said = writeRefusalWords({
      status: 422, code: "configuration.invalid", params: { keys: ["providers.Searchable.tmdb"], codes: [code] } });
    expect(i18next.exists(`settings.invalidReasons.${code}`)).toBe(true);
    expect(said).toBe(i18next.t(`settings.invalidReasons.${code}`));
    for (const words of [fr, en]) expect(Object.keys(words.settings.invalidReasons)).toContain(code);
  });
});
