// « Se déconnecter » with a change unsaved asks first, as « Retour » and the tabs do.
//
// WHAT THIS HOLDS. The sign-out left at once and what was typed in a setting or on a screen was lost without a word.
// The verb the account page, the account's panel and the no-access page all press is the one run here.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../i18n";
import type { DialogDescriptor } from "../ui/dialog/contract";

const doors = vi.hoisted(() => ({
  verbs: new Map<string, () => unknown>(),
  asked: [] as unknown[],
  made: [] as string[],
  edits: { count: 0, taken: true },
  page: "profile",
}));
vi.mock("./entry", () => ({ signOut: async () => void doors.made.push("signed out") }));
vi.mock("../lib/verbs", () => ({ registerVerb: (name: string, act: () => unknown) => void doors.verbs.set(name, act) }));
vi.mock("../features/account/session-end", () => ({}));
vi.mock("../lib/shell-doors", () => ({
  bridge: {},
  dialog: { open: (descriptor: unknown) => doors.asked.push(descriptor), close: vi.fn() },
  panel: { close: () => void doors.made.push("panel closed"), produce: vi.fn() },
}));
vi.mock("../lib/store-access", () => ({ store: { read: () => ({ state: { page: doors.page } }) } }));
vi.mock("./navigation", () => ({
  rowFor: (page: string) => (page === "trackers" ? { holdsEdits: true, labelKey: "navigation.pages.trackers" } : undefined),
}));
vi.mock("./page-switch", () => ({ walk: { driven: false, afterUnwind: null, passOverEntry: () => undefined } }));
vi.mock("../lib/pending-edits-door", () => ({
  pendingEdits: () => ({
    waiting: () => doors.edits.count,
    save: async () => {
      doors.made.push("settings saved");
      if (doors.edits.taken) doors.edits.count = 0;
    },
    drop: () => {
      doors.made.push("settings dropped");
      doors.edits.count = 0;
    },
  }),
}));

await import("../features/account/verbs");
const drafts = await import("../lib/screen-draft");

/** The question asked last. */
const question = () => doors.asked.at(-1) as DialogDescriptor;
/** Presses « Se déconnecter ». */
const press = () => void doors.verbs.get("signout")!();

/** Taps one of the question's choices. */
async function choose(position: number): Promise<void> {
  question().actions[position].run?.();
  await new Promise((resolve) => setTimeout(resolve));
}

/** Holds a change on a screen drawn, or left under another. */
function draft(waiting: number, save?: () => Promise<boolean>): void {
  drafts.keepDraft("/quality/tvdb:42", { exception: true });
  drafts.sayDrawn("/quality/tvdb:42", { nameKey: "screens.profile.name", waiting, save });
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  drafts.forgetDrafts();
  doors.asked.length = 0;
  doors.made.length = 0;
  Object.assign(doors.edits, { count: 0, taken: true });
  doors.page = "profile";
  vi.stubGlobal("history", { state: null });
});

describe("« Se déconnecter »", () => {
  it("signs out at one tap when nothing waits", () => {
    draft(0);
    press();

    expect(doors.asked).toEqual([]);
    expect(doors.made).toEqual(["signed out"]);
  });

  it("asks before anything is sent while a setting waits", async () => {
    doors.edits.count = 1;
    press();

    expect(doors.made).toEqual([]);
    expect(question().actions.map((action) => action.text))
      .toEqual(["Enregistrer", "Abandonner les modifications", "Rester sur Réglages"]); // french-ok: the rendered copy
    await choose(2);
    expect(doors.made).toEqual(["panel closed"]);
  });

  it("names the page that holds the setting", () => {
    doors.edits.count = 1;
    doors.page = "trackers";
    press();

    expect(question().actions[2].text).toBe("Rester sur Trackers"); // french-ok: the rendered copy
  });

  it("saves, then signs out; stays signed in where a save is refused", async () => {
    doors.edits.count = 2;
    doors.edits.taken = false;
    press();
    await choose(0);
    expect(doors.made).toEqual(["settings saved"]);

    doors.edits.taken = true;
    press();
    await choose(0);
    expect(doors.made).toEqual(["settings saved", "settings saved", "signed out"]);
  });

  it("drops the setting and the screen's change, then signs out", async () => {
    doors.edits.count = 1;
    draft(1, async () => true);
    press();
    expect(question().body[0]).toMatchObject({ runs: [{ text: expect.stringContaining("2 ") }] });
    await choose(1);

    expect(doors.made).toEqual(["settings dropped", "signed out"]);
    expect(drafts.anyDraft()).toBe(false);
  });

  it("offers no save for a form nothing but its button sends", async () => {
    draft(1);
    press();

    expect(question().actions.map((action) => action.text))
      .toEqual(["Abandonner la saisie", "Rester sur Profil de qualité"]); // french-ok: the rendered copy
    await choose(0);
    expect(doors.made).toEqual(["signed out"]);
  });
});
