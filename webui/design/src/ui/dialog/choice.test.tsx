// A choice of a confirmation: the first act chosen, or none while nobody can say which was meant.
//
// WHAT MAKES THIS NON-VACUOUS. The dialog itself is rendered: an option drawn chosen, a chosen one's blocks missing,
// or a confirming button that can be taken before the choice is made fails here.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { Dialog } from "./index";

/**
 * The confirmation of a choice between two acts, as it opens.
 *
 * @param open Whether nothing is chosen yet.
 * @returns Its markup.
 */
const drawn = (open: boolean) => renderToStaticMarkup(
  <Dialog open close={() => undefined} descriptor={{
    heading: "h",
    body: [{
      type: "choice", label: "what goes", open, choose: () => undefined,
      options: ["first", "second"].map((name) => ({ label: name, body: [{ type: "paragraph", runs: [{ text: `takes ${name}` }] }] })),
    }],
    actions: [{ text: "sure", tone: "danger", afterChoice: true, run: () => undefined }, { text: "no", dismiss: true }],
  }} />,
);

/** What each option says of itself, in order. */
const checked = (markup: string) => [...markup.matchAll(/role="radio" aria-checked="(\w+)"/g)].map(([, said]) => said);
/** The buttons that cannot be taken. */
const disabled = (markup: string) => [...markup.matchAll(/<button[^>]*\sdisabled=""[^>]*>([^<]*)</g)].map(([, text]) => text);

describe("a choice", () => {
  it("stands on its first option, says what that one takes and nothing of the others", () => {
    const markup = drawn(false);
    expect(checked(markup)).toEqual(["true", "false"]);
    expect(markup).toContain("takes first");
    expect(markup).not.toContain("takes second");
    expect(disabled(markup)).toEqual([]);
  });

  it("stands on none while it is open, and its act cannot be taken", () => {
    const markup = drawn(true);
    expect(checked(markup)).toEqual(["false", "false"]);
    expect(markup).not.toContain("takes ");
    expect(disabled(markup)).toEqual(["sure"]);
  });
});
