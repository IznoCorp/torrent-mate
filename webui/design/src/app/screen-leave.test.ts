// Leaving a screen with changes unsaved asks, whichever way one leaves — as Réglages does.
//
// WHAT THIS HOLDS. A tick made on a follow's quality page was dropped by « Retour » without a word (played on dev,
// 2026-12-26). The draft now outlives its screen, the ladder holds the Retour that stepped off it, and the three
// choices of Réglages are offered. Nothing waiting asks nothing.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../i18n";
import type { DialogDescriptor } from "../ui/dialog/contract";

const doors = vi.hoisted(() => ({
  steps: [] as string[],
  asked: [] as unknown[],
  edits: { count: 0 },
}));
vi.mock("../lib/shell-doors", () => ({
  bridge: { back: () => doors.steps.push("back"), forward: () => doors.steps.push("forward") },
  dialog: { open: (descriptor: unknown) => doors.asked.push(descriptor), close: vi.fn() },
  icons: {}, screens: {}, panel: {}, toast: {}, redraw: vi.fn(),
}));
vi.mock("../lib/store-access", () => ({ store: { read: () => ({ state: { page: "acq" } }) } }));
vi.mock("./navigation", () => ({ rowFor: () => undefined }));
vi.mock("./page-switch", () => ({ walk: { driven: false, afterUnwind: null, passOverEntry: () => doors.steps.push("pass over") } }));
vi.mock("../lib/pending-edits-door", () => ({
  pendingEdits: () => ({ waiting: () => doors.edits.count, save: async () => undefined, drop: vi.fn() }),
}));

const { heldLeave, heldScreen } = await import("./leave-confirm");
const { walk } = await import("./page-switch");
const drafts = await import("../lib/screen-draft");

const SCREEN = "/quality/tvdb:42";

/** Puts the reader at an address, as a Retour lands. */
function at(address: string): void {
  vi.stubGlobal("location", { pathname: encodeURI(address), search: "" });
}

/** Draws the screen with some changes unsaved. */
function drawn(waiting: number, save: () => Promise<boolean> = async () => true): void {
  drafts.keepDraft(SCREEN, { exception: true });
  drafts.sayDrawn(SCREEN, { nameKey: "screens.profile.name", waiting, save });
}

/** The question asked last. */
const question = () => doors.asked.at(-1) as DialogDescriptor;

/** Taps one of the question's choices. */
async function choose(position: number): Promise<void> {
  question().actions[position].run?.();
  await new Promise((resolve) => setTimeout(resolve));
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  drafts.forgetDrafts();
  doors.steps.length = 0;
  doors.asked.length = 0;
  doors.edits.count = 0;
  walk.afterUnwind = null;
  walk.driven = false;
  vi.stubGlobal("history", { state: null });
});

describe("the way back off a screen with a change unsaved", () => {
  it("is stepped back onto, and asks what becomes of it", () => {
    drawn(1);
    at("/acquisition");

    expect(heldScreen(encodeURI(SCREEN))).toBe(true);
    expect(doors.steps).toEqual(["pass over", "forward"]);
    walk.afterUnwind?.();

    expect(question().heading).toBe("Modifications non enregistrées"); // french-ok: the rendered copy
    expect(question().actions.map((action) => action.text))
      .toEqual(["Enregistrer", "Abandonner les modifications", "Rester sur Profil de qualité"]); // french-ok: the rendered copy
  });

  it("leaves once saved, stays when the save was refused, and leaves with the change dropped", async () => {
    const answers = [false, true];
    drawn(1, async () => answers.shift()!);
    at("/acquisition");
    heldScreen(encodeURI(SCREEN));
    walk.afterUnwind?.();

    await choose(0);
    expect(doors.steps).toEqual(["pass over", "forward"]);
    await choose(0);
    expect(doors.steps).toEqual(["pass over", "forward", "back"]);
    expect(heldScreen(encodeURI(SCREEN))).toBe(false);

    drawn(1);
    heldScreen(encodeURI(SCREEN));
    walk.afterUnwind?.();
    await choose(1);
    expect(doors.steps.at(-1)).toBe("back");
    expect(heldScreen(encodeURI(SCREEN))).toBe(false);
  });

  it("asks nothing when nothing waits, nor for a layer closed over the screen", () => {
    drawn(0);
    at("/acquisition");
    expect(heldScreen(encodeURI(SCREEN))).toBe(false);

    drawn(1);
    at(SCREEN);
    expect(heldScreen(encodeURI(SCREEN))).toBe(false);
    expect(doors.asked).toEqual([]);
  });

  // Left by a jump of the history or a lost session, the screen is not what the next Retour steps off.
  it("asks nothing for a way back that stepped off another page, the draft's screen left some other way", () => {
    drawn(1);
    at("/media");

    expect(heldScreen("/acquisition")).toBe(false);
    expect(doors.steps).toEqual([]);
  });

  it("writes once for a save asked twice", async () => {
    let writes = 0;
    drawn(1, async () => { writes += 1; return true; });
    const draft = drafts.draftsHeld(SCREEN)!;

    await Promise.all([draft.save!(), draft.save!()]);

    expect(writes).toBe(1);
  });
});

// PLAYED ON DEV, 2026-12-26: « Retour » dropped what was typed in the creation of a role or of an account.
describe("the way back off a creation half filled", () => {
  it("asks, and offers no save: nothing but its own button creates", async () => {
    drafts.sayDrawn("/accounts/new", { nameKey: "screens.accounts.accountCreate.title", waiting: 2 });
    at("/accounts");

    expect(heldScreen("/accounts/new")).toBe(true);
    walk.afterUnwind?.();

    expect(question().heading).toBe("Saisie non terminée"); // french-ok: the rendered copy
    expect(question().actions.map((action) => action.text))
      .toEqual(["Abandonner la saisie", "Rester sur Nouveau compte"]); // french-ok: the rendered copy
    await choose(0);
    expect(doors.steps).toEqual(["pass over", "forward", "back"]);
    expect(heldScreen("/accounts/new")).toBe(false);
  });
});

describe("a page chosen from the bar over a screen with a change unsaved", () => {
  it("asks first, the page the screen stands on included", async () => {
    drawn(2);
    at(SCREEN);
    const left = vi.fn();

    expect(heldLeave("acq", left)).toBe(true);
    expect(left).not.toHaveBeenCalled();
    await choose(1);

    expect(left).toHaveBeenCalledTimes(1);
  });

  it("asks nothing on another page once the screen is no longer drawn", () => {
    drawn(1);
    at("/library");

    expect(heldLeave("cfg", vi.fn())).toBe(false);
    expect(doors.asked).toEqual([]);
  });
});
