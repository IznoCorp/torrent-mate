// The ceiling's notice joins its list in the interface's language, never in French whatever it reads.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import i18next from "../i18n";

vi.mock("../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../lib/account")>()),
  useRights: () => ({ forbidden: ["configuration.write", "pipeline.control"], holds: () => false }),
}));

afterEach(() => i18next.changeLanguage("fr"));

describe("the ceiling notice in the English interface", () => {
  it("joins the forbidden writes the English way", async () => {
    await i18next.changeLanguage("en");
    const { CeilingNotice } = await import("./ceiling-notice");
    const html = renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(CeilingNotice)));
    expect(html).toContain(" and ");
    expect(html).not.toContain(" et ");
  });
});
