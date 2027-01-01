// The standing words of an act under way name the act alone, never its control's second line.
//
// WHAT MAKES THIS NON-VACUOUS. A panel's button may carry a line under its act (« Camille le suit encore. »); its
// `textContent` is both, glued with no space. The stand-in answers as that button does.
import { describe, expect, it } from "vitest";

import i18next from "../i18n";
import { fillToastDoor } from "./shell-doors";
import { runVerb } from "./verbs";

const screen = { shown: null as { message: string } | null };
fillToastDoor({
  show: (said: { message: string }) => void (screen.shown = said),
  hide: () => void (screen.shown = null),
  read: () => ({ message: screen.shown, shown: screen.shown !== null, edge: "bottom" }),
} as never);

describe("the words of an act under way", () => {
  it("are the button's first line alone", () => {
    const detail = { textContent: "Camille Essai le suit encore." };
    const button = {
      textContent: "Ne plus suivreCamille Essai le suit encore.",
      querySelector: (selector: string) => (selector === '[data-part="action/detail"]' ? detail : null),
      closest: (selector: string) => (selector === "#sheet" ? {} : null),
      getAttribute: () => null,
      setAttribute: () => undefined,
      removeAttribute: () => undefined,
    } as unknown as HTMLElement;

    void runVerb(() => new Promise<void>(() => undefined), "", button);

    expect(screen.shown?.message).toBe(i18next.t("message.underWay", { act: "Ne plus suivre" }));
  });
});
