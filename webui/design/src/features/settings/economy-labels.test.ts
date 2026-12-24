// Two settings of each tracker's economy read their raw English key in Réglages (row 908): « account min ratio »
// and « seed time only » fell through to the machine word.
//
// WHAT MAKES THIS NON-VACUOUS. The label is read through the one naming every setting goes through, and set beside
// the machine word it fell back to: without an entry in the table, the row reads that word, and it has no note.
import { describe, expect, it } from "vitest";
import i18next from "../../i18n";
import { settingLabels, settingNote } from "./labels";
import type { Setting } from "./types";

/** The economy fields, by their key's leaf. */
const FIELDS = ["min_ratio", "account_min_ratio", "seed_time_only"];

/**
 * One economy setting of an invented tracker.
 *
 * @param field The field's leaf.
 * @returns The setting, as the settings read answers one.
 */
function economy(field: string): Setting {
  return { file: "tracker", key: `tracker.providers.example.org.economy.${field}`, type: "number", raw: 1 };
}

describe.each(["fr", "en"])("a tracker's economy fields, in %s", (language) => {
  it.each(FIELDS)("names %s in words, never by its key", async (field) => {
    await i18next.changeLanguage(language);
    const label = settingLabels.label(economy(field));
    expect(label).not.toContain(field.replace(/_/g, " "));
    expect(label.endsWith(` — ${i18next.t(`settings.labels.${field}`)}`)).toBe(true);
  });

  it.each(FIELDS)("explains %s with a note", async (field) => {
    await i18next.changeLanguage(language);
    const notes = i18next.getResource(language, "translation", "settings.notes") as Record<string, string>;
    expect(settingNote(economy(field).key)).toBeTruthy();
    expect(settingNote(economy(field).key)).toBe(notes[`tracker.providers.*.economy.${field}`]);
  });
});

// The leaf `min_ratio` names the tracker's per-torrent floor now; the ingest floor, which shares the leaf, keeps its
// own words by its full path.
describe("the ingest floor, which shares the leaf `min_ratio`", () => {
  it("keeps its own label, never the tracker obligation's", async () => {
    await i18next.changeLanguage("fr");
    const ingest = settingLabels.label({ file: "ingest", key: "ingest.min_ratio", type: "number", raw: 0 });
    expect(ingest).toBe(i18next.getResource("fr", "translation", "settings.labels")["ingest.min_ratio"]);
    expect(ingest).not.toBe(i18next.t("settings.labels.min_ratio"));
  });
});
