// A dispatch a sandbox's guard refused is said plainly on the run page (row 718).
//
// WHAT MAKES THIS NON-VACUOUS. The run is worded by `runErrorInWords`, as the run page words it, from the code and
// facts the engine serves. Before row 718 the sentence carried the guard's raw English line as its `reason`: the
// first case goes red on it. A dispatch refused for any other reason keeps its own sentence (the second case).
import { beforeEach, describe, expect, it } from "vitest";
import i18next from "../../lib/unit-words";
import { runErrorDetail, runErrorInWords } from "../../lib/reasons";

const RAW = "Sandbox guard refused the destination: outside";

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("a dispatch refused on the run page", () => {
  it("says a destination outside this environment's folders plainly, never the guard's raw line", () => {
    const said = runErrorInWords({
      error: RAW, errorCode: "dispatch_refused",
      errorParams: { action: "error", reason: RAW, refusal: "outside_sandbox" },
    });
    expect(said).toBe(i18next.t("screens.run.dispatchOutsideSandbox"));
    expect(said).not.toContain(RAW);
    expect(runErrorDetail({
      error: RAW, errorCode: "dispatch_refused", errorParams: { action: "error", reason: RAW, refusal: "outside_sandbox" },
    })).toBeNull();
  });

  it("keeps its own sentence for any other refusal", () => {
    const said = runErrorInWords({
      error: "dispatch skipped: disk full", errorCode: "dispatch_refused",
      errorParams: { action: "skipped", reason: "disk full" },
    });
    expect(said).toBe(i18next.t("screens.run.errors.dispatch_refused", { action: "skipped", reason: "disk full" }));
  });
});
