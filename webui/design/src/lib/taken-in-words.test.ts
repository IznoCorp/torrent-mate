// What a tracker counts for a download already taken, said so that the whole household understands it.
import i18next from "i18next";
import { expect, it } from "vitest";
import "../i18n";
import { takenInWords } from "./ratio-cost";

const cost = (downloadFactor: number | null) => ({
  sizeBytes: 1024 ** 3, downloadFactor, costBytes: downloadFactor === null ? null : downloadFactor * 1024 ** 3,
});

it("says free, counted or unknown, and never « ratio »", () => {
  expect(takenInWords(cost(0))).toBe(i18next.t("panels.journey.takenFree"));
  expect(takenInWords(cost(null))).toBe(i18next.t("panels.journey.takenUncounted"));
  expect(takenInWords(cost(1))).toMatch(/1,0/);
  for (const factor of [0, 1, null]) expect(takenInWords(cost(factor))).not.toMatch(/ratio|release/i);
});
