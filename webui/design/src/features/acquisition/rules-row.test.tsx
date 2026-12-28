// The door to the follow rules never says « none » of what was not read.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

import i18next from "../../i18n";

const held = vi.hoisted(() => ({ answer: {} as { data?: unknown; isError: boolean } }));
vi.mock("@tanstack/react-query", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@tanstack/react-query")>()),
  useQuery: () => held.answer,
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({ holds: () => true }),
}));
const { RulesRow } = await import("./rules-row");

const drawn = (answer: typeof held.answer): string => {
  held.answer = answer;
  return renderToStaticMarkup(createElement(RulesRow)).replaceAll("&#x27;", "'");
};

beforeEach(async () => { await i18next.changeLanguage("fr"); });

describe("the row of the follow rules", () => {
  it("says that they could not be read, and not that there is none", () => {
    const html = drawn({ isError: true });
    expect(html).toContain(i18next.t("screens.rules.entryFailed"));
    expect(html).not.toContain(i18next.t("screens.rules.entryNone"));
    expect(html).toContain("data-rules");
  });

  it("says what a rule is for when there is none, and their number otherwise, a failed second read included", () => {
    expect(drawn({ data: [], isError: false })).toContain(i18next.t("screens.rules.entryNone"));
    const rules = [{ counts: { proposed: 4 } }];
    expect(drawn({ data: rules, isError: true })).toContain(i18next.t("screens.rules.entryCount", { count: 1 }));
  });
});
