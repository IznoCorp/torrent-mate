// A line never breaks inside an hour, nor between a French quotation and its closing mark.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import i18next from "../i18n";
import { FactRows } from "./fact-rows";

await i18next.changeLanguage("fr");

describe("a fact row's text", () => {
  it("holds an hour and a quotation's marks together", () => {
    const row = { label: "14/08 07 h 08", secondaryLine: "à 09 h 15 · « tenu »" }; // french-ok: the shapes the rows carry
    const markup = renderToStaticMarkup(createElement("ol", null, createElement(FactRows, { rows: [row] })));
    expect(markup).toContain("07\u00a0h\u00a008");
    expect(markup).toContain("09\u00a0h\u00a015");
    expect(markup).toContain("«\u00a0tenu\u00a0»");
  });

  it("keeps a code name as an attribute for the rules, and never prints it", () => {
    const row = { label: "Nom", value: "izno", fact: "web.username" };
    const markup = renderToStaticMarkup(createElement("ol", null, createElement(FactRows, { rows: [row] })));
    expect(markup).toContain('data-fact="web.username"');
    expect(markup.replace(/<[^>]*>/g, " ")).not.toContain("web.username");
  });

  it("holds the closing mark of the schedulers' note to its word", () => {
    const note = i18next.t("screens.system.schedulerRest");
    expect(note).toContain("»");
    expect(note).not.toMatch(/ »|« /);
  });
});
