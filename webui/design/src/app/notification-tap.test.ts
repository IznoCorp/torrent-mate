// Which messages the page takes for a notification's tap, and what it answers.
//
// WHAT THIS HOLDS. The landing itself is read in a real browser (`tests/app_e2e/test_notification_tap.py`); here is
// its edge: a message from anything but our own worker, an address of another origin, a tap read too late, one said
// twice and one received at the sign-in screen send the page nowhere.
import { beforeEach, describe, expect, it, vi } from "vitest";

const went = vi.hoisted(() => ({ pages: [] as unknown[], screens: [] as string[], held: false }));
vi.mock("./arrival", () => ({ reopenPanelWhenReady: vi.fn() }));
vi.mock("./frame-verbs", () => ({
  landOnPage: (page: string, dials: object) => went.pages.push([page, dials]),
  landOnScreen: (address: string) => went.screens.push(address),
}));
vi.mock("./layers", () => ({ registeredLayers: { isOpen: () => false, close: vi.fn() } }));
vi.mock("./leave-confirm", () => ({ heldLeave: () => went.held }));
vi.mock("./page-switch", () => ({ walk: { afterUnwind: null } }));
vi.mock("../lib/shell-doors", () => ({ bridge: {} }));

const ORIGIN = "https://tm.example";
const gate = { hidden: true };
const assign = vi.fn();
let hear: (event: unknown) => void = () => undefined;
vi.stubGlobal("location", { origin: ORIGIN, pathname: "/system", search: "", assign });
vi.stubGlobal("document", { getElementById: () => gate });
vi.stubGlobal("navigator", { serviceWorker: { addEventListener: (_: string, listener: typeof hear) => { hear = listener; } } });
(await import("./notification-tap")).installNotificationTap();

let count = 0;

/** Says a tap to the page, and gives what it answered: nothing for a message it leaves alone. */
function said(tap: object = {}, source: unknown = { scriptURL: `${ORIGIN}/sw.js` }): boolean | undefined {
  const answers: boolean[] = [];
  count += 1;
  hear({
    source,
    data: { type: "notification-tap", id: `tap ${count}`, link: "/acquisition?tab=todo", until: Date.now() + 1_000, ...tap },
    ports: [{ postMessage: (answer: boolean) => answers.push(answer) }],
  });
  return answers[0];
}

beforeEach(() => {
  went.pages.length = 0;
  went.screens.length = 0;
  went.held = false;
  gate.hidden = true;
  assign.mockClear();
});

describe("a notification's tap, on the page", () => {
  it("goes to the page or the screen the address names, and says it took it", () => {
    expect([said(), said({ link: "/media/tvdb/81189?kind=show" })]).toEqual([true, true]);
    expect(went.pages).toEqual([["acq", { acqTab: "todo" }]]);
    expect(went.screens).toEqual(["/media/tvdb/81189?kind=show"]);
  });

  it("goes nowhere while the question about what is not saved is open", () => {
    went.held = true;
    expect(said()).toBe(true);
    expect(went.pages).toEqual([]);
  });

  it("goes there once when it is said twice", () => {
    expect([said({ id: "same" }), said({ id: "same" })]).toEqual([true, true]);
    expect(went.pages).toHaveLength(1);
  });

  it.each([
    ["another script of the origin", { scriptURL: `${ORIGIN}/other.js` }],
    ["a worker of another origin", { scriptURL: "https://evil.example/sw.js" }],
    ["no worker", null],
  ])("leaves alone a message from %s", (_, source) => {
    expect(said({}, source)).toBeUndefined();
    expect(went.pages).toEqual([]);
  });

  it("leaves to the worker a tap read after its time: a page a phone froze", () => {
    expect(said({ until: Date.now() - 1 })).toBeUndefined();
    expect(went.pages).toEqual([]);
  });

  it.each(["https://evil.example/system", "//evil.example/", "javascript:alert(1)", "/\\evil.example"])("refuses %s", (link) => {
    expect(said({ link })).toBe(false);
    expect([went.pages, went.screens, assign.mock.calls]).toEqual([[], [], []]);
  });

  it("says no at the sign-in screen", () => {
    gate.hidden = false;
    expect(said()).toBe(false);
    expect(went.pages).toEqual([]);
  });

  it("loads an address this version does not serve, a newer one's, unless the question holds it", () => {
    expect(said({ link: "/not-yet-known?x=1" })).toBe(true);
    expect(assign).toHaveBeenCalledExactlyOnceWith("/not-yet-known?x=1");
    went.held = true;
    said({ link: "/not-yet-known?x=2" });
    expect(assign).toHaveBeenCalledOnce();
  });
});
