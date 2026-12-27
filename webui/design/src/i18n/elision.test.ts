// « de » before a name that starts with a vowel is elided, in every sentence that puts a bare name after it (preprod
// reading, 2026-12-27: « La demande de Avatar 5 est abandonnée »).
//
// WHAT MAKES THIS NON-VACUOUS. The sentences are the catalogue's own, read through the interpolation every screen
// uses; before the fix each of them answers « de Avatar », « de Alice ».
import { afterAll, beforeEach, describe, expect, it } from "vitest";
import i18next from "./index";

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});
afterAll(async () => {
  await i18next.changeLanguage("fr");
});

describe("a name after « de »", () => {
  it.each([
    ["verbs.acquisition.requestDrop.bodyBefore", { title: "Avatar 5" }, "La demande d'Avatar 5"],
    ["surfaces.card.sheetOf", { title: "Épisode zéro" }, "Fiche d'Épisode zéro"], // french-ok: the words drawn
    ["surfaces.card.sheetOf", { title: "Matrix" }, "Fiche de Matrix"], // french-ok: the words drawn
    ["surfaces.card.sheetOf", { title: "1917" }, "Fiche de 1917"], // french-ok: the words drawn
    ["screens.torrents.crossSeedOf", { title: "Oppenheimer" }, "cross-seed d'Oppenheimer"],
  ])("is elided only where it starts with a vowel (%s, %o)", (key, values, said) => {
    expect(i18next.t(key, values)).toBe(said);
  });

  it("leaves a quoted title alone, and every English sentence", async () => {
    expect(i18next.t("verbs.acquisition.requestDrop.heading", { title: "Avatar 5" })).toContain("de «");
    await i18next.changeLanguage("en");
    expect(i18next.t("surfaces.card.sheetOf", { title: "Avatar" })).not.toContain("d'");
  });
});
