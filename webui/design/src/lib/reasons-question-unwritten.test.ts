// A medium nobody could be asked about says so, and that the next run asks again.
import { describe, expect, it } from "vitest";
import i18next from "./unit-words";
import { knownReasonInWords, reasonInWords } from "./reasons";

describe("the reason of a question that could not be written", () => {
  const reason = { code: "step.scrape.failed" as const, params: { name: "Heat", cause: "question_unwritten" } };

  it("says it is asked again, by its own sentence", () => {
    const own = i18next.t("reasons.step.scrape.failedQuestionUnwritten", { name: "Heat" });
    expect(own).toContain("Heat");
    expect(reasonInWords(reason)).toBe(own);
    expect(knownReasonInWords(reason)).toBe(own);
  });

  it("leaves any other failed identification to its class", () => {
    const other = { code: "step.scrape.failed" as const, params: { name: "Heat", errorClass: "KeyError" } };
    expect(reasonInWords(other)).toContain("KeyError");
  });
});
