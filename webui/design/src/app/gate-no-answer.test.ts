// A password sign-in the server never answered is not « bad credentials » (journeys 2026-12-25).
//
// WHAT MAKES THIS NON-VACUOUS. The gate's password door is driven as a person does — its form submitted —
// over a stand-in document, once with a network that refuses the credentials and once with one that does
// not answer at all, and the refusal line is read: both said « Identifiants invalides », though nothing
// had been checked the second time.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../i18n";

// THE FRAME IS NOT WHAT IS READ HERE: landing after a sign-in moves pages the stand-in document does not hold.
vi.mock("./frame-verbs", () => ({ landSignedIn: () => {} }));
vi.mock("./navigation", () => ({ entryPageFor: () => "" }));

/** One element of the stand-in document: what the gate reads and writes. */
type FakeElement = {
  hidden: boolean;
  textContent: string;
  listeners: Record<string, (event: unknown) => void>;
  [key: string]: unknown;
};

/**
 * An element the gate can fill and listen on.
 *
 * @returns The element.
 */
function element(): FakeElement {
  const made: FakeElement = {
    dataset: {},
    hidden: true,
    textContent: "",
    listeners: {},
    setAttribute: (name: string, value: string) => {
      made[name] = value;
    },
    append: () => {},
    insertBefore: () => {},
    closest: () => null,
    querySelector: () => null,
    reset: () => {},
    addEventListener: (type: string, listener: (event: unknown) => void) => {
      made.listeners[type] = listener;
    },
  };
  return made;
}

let form: FakeElement;
let refusal: FakeElement;

// THE SENTENCES, WRITTEN OUT: reading them from the catalogue would make the test agree with the code.
const INVALID = "Identifiants invalides"; // french-ok: the refused credentials' sentence
const NO_ANSWER = "Le serveur n'a pas répondu"; // french-ok: the first words of the unanswered request's sentence

/** Submits the password form and waits until every promise the gate chained has run. */
async function submit(): Promise<void> {
  const { installGate } = await import("./gate");
  installGate(() => {});
  form.listeners.submit({ preventDefault: () => {}, currentTarget: form });
  for (let turn = 0; turn < 20; turn += 1) await new Promise((done) => setTimeout(done, 0));
}

beforeEach(async () => {
  vi.resetModules();
  await i18next.changeLanguage("fr");
  form = element();
  refusal = element();
  const login = element();
  vi.stubGlobal("document", {
    createElement: () => element(),
    querySelector: (selector: string) =>
      selector === "#loginform" ? form : selector === "#login" ? login : selector === "#loginerr" ? refusal : null,
  });
  vi.stubGlobal("FormData", class {
    get(name: string): string | null {
      return { username: "owner@example.invalid", password: "a password" }[name] ?? null;
    }
  });
  vi.stubGlobal("window", { addEventListener: () => {}, removeEventListener: () => {} });
});

afterEach(() => vi.unstubAllGlobals());

describe("the password door's refusal line", () => {
  it("says the credentials are refused when the server refuses them", async () => {
    vi.stubGlobal("fetch", async () => new Response(JSON.stringify({ code: "auth.refused" }), { status: 401 }));

    await submit();

    expect(refusal.hidden).toBe(false);
    expect(refusal.role).toBe("alert");
    expect(refusal.textContent).not.toContain(NO_ANSWER);
  });

  it("says the server did not answer when it did not, never that the credentials are bad", async () => {
    vi.stubGlobal("fetch", async () => {
      throw new TypeError("network down");
    });

    await submit();

    expect(refusal.hidden).toBe(false);
    expect(refusal.textContent).toContain(NO_ANSWER);
    expect(refusal.textContent).not.toContain(INVALID);
  });
});
