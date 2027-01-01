// Row 954: a dead download whose replacement the reswitch holds back — the words, said once.
import { describe, expect, it } from "vitest";
import i18next from "./unit-words";
import FR from "../i18n/fr.json";
import { withheldChip, withheldSentences, withheldSince, type ReplacementWithheld } from "./replacement-withheld";

const CAUSES = [
  "all_broken", "all_stalled", "marks_unreadable", "download_root_absent", "download_root_unknown",
  "download_root_unmounted", "free_space_unreadable", "disk_full", "client_disconnected", "connection_unreadable",
  "connection_unknown", "client_idle", "transfer_unreadable", "pass_gap", "connection_recent", "size_unknown", "download_path_unknown",
  "no_other_release", "search_unanswered", "seeding_owed", "rules_unknown",
] as const;
const DATE = (epoch: number) => `jour ${epoch}, 14 h 46`;
const held = (reason: string): ReplacementWithheld => ({ reason, since: 100, readAt: 300 }) as ReplacementWithheld;

describe("the words of a held-back replacement", () => {
  it("say since when, then the cause last read and when", () => {
    expect(withheldSentences(held("disk_full"), DATE)).toEqual([
      "Remplacement suspendu depuis le jour\u00a0100,\u00a014\u00a0h\u00a046", // french-ok: the rendered sentence the test asserts, from fr.json's words
      "Cause constatée le jour\u00a0300,\u00a014\u00a0h\u00a046 : le disque de téléchargement est plein", // french-ok: the rendered sentence the test asserts, from fr.json's words
    ]);
    expect(withheldSince(held("disk_full"), DATE)).toBe("Remplacement suspendu depuis le jour\u00a0100,\u00a014\u00a0h\u00a046"); // french-ok: the rendered sentence the test asserts, from fr.json's words
    expect(withheldChip()).toBe("Remplacement suspendu");
  });

  it.each(CAUSES)("spell the cause %s, in a sentence of their own", (reason) => {
    const [, cause] = withheldSentences(held(reason), DATE);
    expect(cause).not.toContain("unknown");
    expect(cause).not.toContain(reason);
    expect(cause).not.toContain("cause inconnue");
  });

  it("spell exactly the causes the contract names, and none for the client that does not answer", () => {
    const spelled = Object.keys(FR.surfaces.withheld.causes).filter((key) => key !== "unknown").sort();
    expect(spelled).toEqual([...CAUSES].sort());
  });

  it("say an unnamed cause unknown, never as its code", () => {
    const [, cause] = withheldSentences(held("a_cause_of_a_newer_server"), DATE);
    expect(cause).toBe("Cause constatée le jour\u00a0300,\u00a014\u00a0h\u00a046 : cause inconnue"); // french-ok: the rendered sentence the test asserts, from fr.json's words
  });

  it("keep a date whole on one line, so a phone's sheet never leaves « 46 » alone", () => {
    const [since] = withheldSentences(held("disk_full"), DATE);
    expect(since).not.toMatch(/\d h \d/);
    expect(since).toContain("14\u00a0h\u00a046");
  });

  it("never use « retenu », which means CHOSEN on these screens", () => {
    expect(JSON.stringify(FR.surfaces.withheld)).not.toMatch(/retenu/i);
    expect(i18next.t("surfaces.withheld.chip")).toBe("Remplacement suspendu");
  });
});
