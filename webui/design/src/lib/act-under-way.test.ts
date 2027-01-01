// An act whose control leaves the screen with its tap is said under way until it lands (played on dev, 2026-12-26).
//
// WHAT MAKES THIS NON-VACUOUS. The panel closes at the tap and its busy button with it: « Chercher maintenant » said
// nothing at all for the seconds the server took. The act is held open here, the panel closed by it, and what is on
// screen read before the answer; an act that says its own word, or whose panel stays, is held to be left alone.
import { beforeEach, describe, expect, it } from "vitest";
import i18next from "../i18n";
import { fillPanelDoor, fillToastDoor } from "./shell-doors";
import { runVerb } from "./verbs";

type Said = { message: string; standing?: boolean };
const screen = { shown: null as Said | null, panelOpen: true };
fillToastDoor({
  show: (said: Said) => void (screen.shown = said),
  hide: () => void (screen.shown = null),
  read: () => ({ message: screen.shown, shown: screen.shown !== null, edge: "bottom" }),
} as never);
fillPanelDoor({ isOpen: () => screen.panelOpen } as never);

const LABEL = "Search now";

/** A button of the panel, or of a swipe row, as the registry reads it. */
function button(place: "panel" | "docked" | "swipe" | "page"): HTMLElement {
  return {
    textContent: `\n ${LABEL} `, getAttribute: () => null, setAttribute: () => undefined, removeAttribute: () => undefined,
    closest: (selector: string) => (selector === "#sheet" ? place === "panel" || place === "docked"
      : selector === "#sheet[data-docked]" ? place === "docked" : place === "swipe") ? {} : null,
  } as unknown as HTMLElement;
}

/** An act the test ends by hand, closing the panel as it starts. */
function act(closes = true) {
  let land = () => undefined as void;
  const promise = new Promise<void>((resolve) => void (land = resolve));
  return { land: async () => { land(); await promise; await Promise.resolve(); }, run: () => { if (closes) screen.panelOpen = false; return promise; } };
}

beforeEach(() => {
  screen.shown = null;
  screen.panelOpen = true;
});

describe("an act whose panel closes at the tap", () => {
  it("is said under way by its button's own words, until it lands", async () => {
    const search = act();
    runVerb(search.run, "", button("panel"));
    expect(screen.shown).toEqual({ message: i18next.t("message.underWay", { act: LABEL }), standing: true });
    await search.land();
    expect(screen.shown).toBeNull();
  });

  it("is said from a swipe row too, whose action slid out of sight", () => {
    runVerb(act().run, "", button("swipe"));
    expect(screen.shown?.message).toBe(i18next.t("message.underWay", { act: LABEL }));
  });

  it("is left to its button from a panel beside its list, which stays", () => {
    screen.panelOpen = false;
    runVerb(act().run, "", button("docked"));
    expect(screen.shown).toBeNull();
  });

  it("leaves an outcome said meanwhile in its place", async () => {
    const search = act();
    runVerb(search.run, "", button("panel"));
    const outcome = { message: "queued" };
    screen.shown = outcome;
    await search.land();
    expect(screen.shown).toBe(outcome);
  });

  it("adds nothing where the panel stays, on the page, or over the act's own word", () => {
    runVerb(act(false).run, "", button("panel"));
    expect(screen.shown).toBeNull();
    runVerb(act().run, "", button("page"));
    expect(screen.shown).toBeNull();
    screen.panelOpen = true;
    const own = { message: "own word" };
    runVerb(() => { screen.shown = own; return act().run(); }, "", button("panel"));
    expect(screen.shown).toBe(own);
  });
});
