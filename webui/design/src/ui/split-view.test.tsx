// A LIST AND ITS DETAIL: one at a time in a narrow container, both in a wide one.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { SplitView } from "./split-view";

const held = vi.hoisted(() => ({ beside: false }));
vi.mock("../lib/beside", () => ({ useBeside: () => held.beside }));

const drawn = (chosen: string | null): string => renderToStaticMarkup(createElement(SplitView, {
  list: (beside: boolean) => createElement("p", null, beside ? "list beside" : "list alone"),
  detail: () => (chosen === null ? null : createElement("p", null, chosen)),
}));

beforeEach(() => {
  held.beside = false;
});

describe("the split view", () => {
  it("shows the list alone while nothing is chosen, and the detail alone once something is", () => {
    expect(drawn(null)).toContain("list alone");
    expect(drawn("one")).toContain("one");
    expect(drawn("one")).not.toContain("list alone");
  });

  it("takes no box of its own in a narrow container", () => {
    const html = drawn("one");
    expect(html).not.toContain("data-split=");
    for (const [, classes] of html.matchAll(/<div[^>]*class="([^"]*)"/g)) expect(classes).toBe("contents");
  });

  it("shows both in a wide container, and says it does", () => {
    held.beside = true;
    const html = drawn("one");
    expect(html).toContain("list beside");
    expect(html).toContain("one");
    expect(html).toContain('data-split="beside"');
  });
});
