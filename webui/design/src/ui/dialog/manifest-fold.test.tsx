// A long manifest folds what it does not name at once, and offers it: nothing a confirmation removes is only counted.
//
// WHAT MAKES THIS NON-VACUOUS. The dialog itself is rendered, so a folded list whose words or whose control are not
// drawn fails here.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { Dialog } from "./index";
import type { DialogBlock } from "./contract";

const drawn = (block: DialogBlock) =>
  renderToStaticMarkup(<Dialog open close={() => undefined} descriptor={{ heading: "h", body: [block], actions: [] }} />);

describe("a manifest", () => {
  it("offers the lines it folds on a control that says it is closed", () => {
    const markup = drawn({
      type: "manifest", entries: [{ text: "first", value: "1" }],
      folded: { open: "two more", close: "fold", entries: [{ text: "second", value: "1" }, { text: "third", value: "1" }] },
    });
    expect(markup).toContain("first");
    expect(markup).not.toContain("second");
    expect(markup).toMatch(/<button[^>]*aria-expanded="false"[^>]*>two more<\/button>/);
  });

  it("draws no control over a list that folds nothing", () => {
    expect(drawn({ type: "manifest", entries: [{ text: "first", value: "1" }] })).not.toContain("<button");
  });
});
