// « Nouvelle règle »: what the form holds back, what it sends, and what it says of what was not read.
//
// THE FORM IS DRAWN FROM ITS DRAFT over answers already held, as a return to it is: no provider is asked here.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it } from "vitest";

import i18next from "../../i18n";
import { forgetDrafts, keepDraft } from "../../lib/screen-draft";
import { rulePreviewQuery } from "./queries";
import { RuleCreateScreen, statedRule, unsentIn } from "./rule-create-screen";

const DRAFT = {
  criterion: "studio", typed: "A24", asked: "A24", subject: { value: "41077", name: "A24" }, kinds: "both", year: "", weekly: null,
} as const;
const PREVIEW = {
  matches: [], total: 0, read: 0, unread: 0, possessionUnknown: false, estimate: { bytes: 0, unknown: 0 }, existingRuleId: null,
};

/** The form's markup, over a draft and what the preview answered, if it did. */
function drawn(draft: Record<string, unknown> | null, preview?: Record<string, unknown>): string {
  forgetDrafts();
  if (draft !== null) keepDraft("/acquisition/rules/new", { ...DRAFT, ...draft });
  const client = new QueryClient();
  const asked = rulePreviewQuery({ criterion: "studio", value: "41077", kinds: "both", sinceYear: null });
  if (preview !== undefined) client.setQueryData(asked.queryKey, { ...PREVIEW, ...preview } as never);
  return renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(RuleCreateScreen))).replaceAll("&#x27;", "'");
}
/** The opening tag that carries a part. */
const tag = (html: string, part: string): string => html.match(new RegExp(`<[a-z]+[^>]*data-part="${part}"[^>]*>`))![0];
/** The opening tag of the button that creates. */
const act = (html: string): string => html.match(/<button[^>]*type="submit"[^>]*>/)![0];

beforeEach(async () => { await i18next.changeLanguage("fr"); });

describe("« Demander automatiquement »", () => {
  it("is off until the person turns it on, and the rule says it asks for nothing", () => {
    const html = drawn(null);
    expect(tag(html, "rule-create/automatic")).toContain('aria-checked="false"');
    expect(html).not.toContain('data-part="rule/weekly"');
    expect(drawn({}, {})).toContain(i18next.t("screens.rules.create.asksNothing"));
  });
});

describe("the button", () => {
  it.each([
    ["nothing is typed", null, undefined],
    ["a name is typed and none of its subjects chosen", { subject: null }, undefined],
    ["the titles are not read yet", {}, undefined],
    ["the year does not read", { year: "20" }, {}],
    ["the account already has the rule", {}, { existingRuleId: 3 }],
  ])("is closed while %s", (_case, draft, preview) => {
    expect(act(drawn(draft, preview))).toContain('disabled=""');
  });

  it("opens once the titles are read", () => {
    expect(act(drawn({}, {}))).not.toContain('disabled=""');
  });
});

describe("what is sent", () => {
  it("is what is shown, and never asks by itself unless it was turned on", () => {
    expect(statedRule(DRAFT, "41077", "both", null)).toEqual({
      criterion: "studio", value: "41077", kinds: "both", sinceYear: null, autoPerWeek: null, label: "A24",
    });
    expect(statedRule({ ...DRAFT, criterion: "title", subject: null, weekly: 3 }, "green lantern", "movie", 2005)).toEqual({
      criterion: "title", value: "green lantern", kinds: "movie", sinceYear: 2005, autoPerWeek: 3,
    });
  });
});

describe("leaving the form", () => {
  it.each([
    ["nothing is typed", "", undefined, false, 0],
    ["a rule is typed", "A24", undefined, false, 1],
    ["its preview says the account has none", "A24", null, false, 1],
    ["the account has the rule: nothing is left to create", "A24", 7, false, 0],
    ["the answer to its creation was lost: « nothing was created » would be a guess", "A24", undefined, true, 0],
  ])("asks or not when %s", (_case, typed, existing, unsure, waiting) => {
    expect(unsentIn(typed, existing, unsure)).toBe(waiting);
  });
});

describe("what could not be read", () => {
  it("is counted, and never said to be no title at all", () => {
    const html = drawn({}, { unread: 2 });
    expect(html).toContain(i18next.t("screens.rules.create.unread", { count: 2 }));
    expect(html).not.toContain(i18next.t("screens.rules.create.noneNow"));
    expect(drawn({}, {})).toContain(i18next.t("screens.rules.create.noneNow"));
  });
});
