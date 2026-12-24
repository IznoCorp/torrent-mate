// A dispatch that said why is worded from its reason on the run page, never from the guard's raw line (row 949).
//
// WHAT MAKES THIS NON-VACUOUS. The run row of a refused dispatch carries the step reason, typed (`failedReason`)
// beside the raw English `reason`. Before row 949 the page said « Rangement … refusé (skipped) : Replace blocked… »
// whatever the code: the first case goes red on it. A row stored before (no `failedReason`) keeps its sentence, and a
// sandbox refusal keeps its plain one, which outranks the reason.
import { beforeEach, describe, expect, it } from "vitest";
import i18next from "../../lib/unit-words";
import { reasonInWords, runErrorInWords } from "../../lib/reasons";

const RAW = "Replace blocked: the library folder carries no provider id - identity unverified (§7).";
const CAUSES = ["old_style_nfo", "no_id", "unreadable", "staged_no_id", "no_common_provider"] as const;

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("a refused dispatch that said why, on the run page", () => {
  it.each(CAUSES)("says the cause %s in words, never the raw line", (cause) => {
    const said = runErrorInWords({
      error: `dispatch skipped: ${RAW}`, errorCode: "dispatch_refused",
      errorParams: { action: "skipped", reason: RAW },
      failedReason: { code: "step.dispatch.identity_unverified", params: { name: "Dune (2021)", cause } },
    });
    expect(said).toBe(i18next.t("reasons.step.dispatch.identity_unverified", {
      name: "Dune (2021)", causeSaid: i18next.t(`reasons.identityCause.${cause}`),
    }));
    expect(said).toContain("Dune (2021)");
    expect(said).not.toContain("Replace blocked");
    expect(said).not.toContain("causeSaid");
  });

  it("names the remedy of an old-style NFO and only of that cause", () => {
    expect(i18next.t("reasons.identityCause.old_style_nfo")).toContain(i18next.t("screens.media.rescrape"));
    for (const cause of CAUSES.filter((one) => one !== "old_style_nfo"))
      expect(i18next.t(`reasons.identityCause.${cause}`)).not.toContain(i18next.t("screens.media.rescrape"));
  });

  it("keeps the old sentence for a run stored before the reason was kept", () => {
    const said = runErrorInWords({
      error: "dispatch skipped: disk full", errorCode: "dispatch_refused",
      errorParams: { action: "skipped", reason: "disk full" },
    });
    expect(said).toBe(i18next.t("screens.run.errors.dispatch_refused", { action: "skipped", reason: "disk full" }));
  });

  it("keeps the code's own sentence for a reason of a code this build has no words for", () => {
    const said = runErrorInWords({
      error: "dispatch skipped: disk full", errorCode: "dispatch_refused",
      errorParams: { action: "skipped", reason: "disk full" },
      failedReason: { code: "step.dispatch.no_such_code", params: { name: "Dune (2021)" } } as never,
    });
    expect(said).toBe(i18next.t("screens.run.errors.dispatch_refused", { action: "skipped", reason: "disk full" }));
  });

  it("keeps the plain sentence of a sandbox refusal, which outranks the reason", () => {
    const said = runErrorInWords({
      error: "dispatch error: outside", errorCode: "dispatch_refused",
      errorParams: { action: "error", reason: "outside", refusal: "outside_sandbox" },
      failedReason: { code: "step.dispatch.destination_refused", params: { name: "Dune (2021)" } },
    });
    expect(said).toBe(i18next.t("screens.run.dispatchOutsideSandbox"));
  });
});

describe("an identity reason stored before its cause existed", () => {
  it.each<Record<string, string>>([{}, { cause: "no_such_cause" }])("says the plain fact, never a placeholder (%j)", (extra) => {
    const said = reasonInWords({ code: "step.dispatch.identity_unverified", params: { name: "Dune (2021)", ...extra } });
    expect(said).toBe(i18next.t("reasons.step.dispatch.identity_unverified", {
      name: "Dune (2021)", causeSaid: i18next.t("reasons.identityCause.unknown"),
    }));
    expect(said).not.toContain("{{");
    expect(said).not.toContain("no_such_cause");
  });
});
