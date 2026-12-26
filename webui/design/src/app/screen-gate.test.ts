// A screen opened by its address is held to the right of the page it hangs under.
//
// WHAT MAKES THIS NON-VACUOUS. The ranking and the global quality profile drew themselves to an account without
// the settings right, and reported the 403 of their reads as a failed read (journeys of 2026-12-25, a guest).
// The decision is read for a guest's rights and for an administrator's.
import { describe, expect, it, vi } from "vitest";

// THE NAVIGATION TABLE LOADS EVERY PAGE, and one of them wires a `resize` listener as it loads.
vi.hoisted(() => {
  vi.stubGlobal("window", { addEventListener: () => undefined });
});

const { screenOpens } = await import("./screen-gate");

/** The rights of an account holding the rights named. */
const rights = (...held: string[]) => ({
  known: true, forbidden: [],
  holds: (right: string) => held.includes(right),
  holdsAny: (asked: readonly string[]) => asked.some((right) => held.includes(right)),
}) as never;

describe("a screen of the settings page", () => {
  it("is closed to an account without the right the page asks", () => {
    expect(screenOpens("cfg", rights("library.read"))).toBe(false);
  });

  it("opens to an account that holds it", () => {
    expect(screenOpens("cfg", rights("configuration.view"))).toBe(true);
  });
});

// Dev, 2026-12-26: a guest opened /add by its address, chose a title, and read a refusal at the last tap.
describe("a screen that asks for more than its page", () => {
  it("is closed to an account whose page opens and whose right is not held", () => {
    expect(screenOpens("acq", rights("library.read"), ["acquisition.request"])).toBe(false);
    expect(screenOpens("acq", rights("acquisition.see.others"), ["acquisition.request"])).toBe(false);
  });

  it("opens to an account that holds it", () => {
    expect(screenOpens("acq", rights("acquisition.request"), ["acquisition.request"])).toBe(true);
  });
});

// Dev, 2026-12-26: a guest opened /dev/lots by its address and read what the work stood at. Each route draws what it
// names, so the gate is one import that a new screen forgets.
describe("the screens the routes draw", () => {
  /** The screens that say the reservation themselves, and the medium's sheet, which every account opens. */
  const OWN = ["account-create", "role-create", "media-sheet"];
  const routes = import.meta.glob<Record<string, { options?: { component?: () => unknown } }>>("../routes/*.tsx");

  it.each(Object.keys(routes))("%s draws a page's frame, or a screen behind its gate", async (path) => {
    const drawn = Object.values(await routes[path]()).map((route) => route.options?.component).filter((one) => one !== undefined);
    expect(drawn.length).toBeGreaterThan(0);
    if (OWN.some((name) => path.endsWith(`/${name}.tsx`))) return;
    for (const component of drawn) {
      if (component.name === "GatedScreen") continue;
      expect(component.toString().replace(/\s/g, ""), `${path} draws itself to any account`).toBe("()=>null");
    }
  });
});

describe("a screen of the acquisition page", () => {
  it("is closed to an account that only reads the library", () => {
    expect(screenOpens("acq", rights("library.read"))).toBe(false);
  });

  it("opens to a requester", () => {
    expect(screenOpens("acq", rights("acquisition.request"))).toBe(true);
  });
});
