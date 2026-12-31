// The counts of a show say apart what comes and what is only asked, on every list.
import { beforeAll, describe, expect, it } from "vitest";
import i18next from "../i18n";
import { heldAndComing, onItsWaySaid } from "./season-standing";

describe("what is on its way, in words", () => {
  beforeAll(async () => { await i18next.changeLanguage("fr"); });
  const coming = (count: number) => i18next.t("common.onItsWay", { count });
  const asked = (count: number) => i18next.t("common.onlyAsked", { count });

  it.each([
    { all: 18, only: 8, words: () => `${coming(10)} · ${asked(8)}` },
    { all: 8, only: 8, words: () => asked(8) },
    { all: 8, only: undefined, words: () => coming(8) },
    { all: 0, only: 0, words: () => null },
  ])("$all on their way, $only of them only asked", ({ all, only, words }) => {
    expect(onItsWaySaid(all, only)).toBe(words());
  });

  it("never counts what is asked as held", () => {
    expect(heldAndComing(0, 46, 46, 46)).toBe(`0/46 · ${asked(46)}`);
  });
});
