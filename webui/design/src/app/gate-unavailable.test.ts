// A 503 of the Plex door says what the server said of it, and a server error is never « bad credentials ».
//
// WHAT MAKES THIS NON-VACUOUS. The gate is driven as a person does — Plex's button tapped, the password form
// submitted — over a stand-in document whose parts are found by their `data-part`, and the lines the person
// reads are read. Row 741: an installation with no Plex server answered 503 `plex.server_unreachable`, said
// « Plex ne répond pas ». Row 666: a proxy's 502 with no coded body at sign-in said « Identifiants invalides »,
// though nothing had been checked.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../i18n";

// THE FRAME IS NOT WHAT IS READ HERE: landing after a sign-in moves pages the stand-in document does not hold.
vi.mock("./frame-verbs", () => ({ landSignedIn: () => {} }));
vi.mock("./navigation", () => ({ entryPageFor: () => "" }));

/** One element of the stand-in document: what the gate reads and writes. */
type FakeElement = {
  dataset: Record<string, string>;
  hidden: boolean;
  textContent: string;
  listeners: Record<string, (event: unknown) => void>;
  [key: string]: unknown;
};

/**
 * An element the gate can build, fill and listen on.
 *
 * @returns The element.
 */
function element(): FakeElement {
  const made: FakeElement = {
    dataset: {},
    hidden: false,
    textContent: "",
    listeners: {},
    setAttribute: () => {},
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

let created: FakeElement[];
let form: FakeElement;
let refusal: FakeElement;

/**
 * A part the gate built, by its name.
 *
 * @param name The part's name under `login/`.
 * @returns The element.
 */
function part(name: string): FakeElement {
  const found = created.find((one) => one.dataset.part === `login/${name}`);
  if (!found) throw new Error(`the gate built no part ${name}`);
  return found;
}

/** Waits until every promise the gate chained has run. */
async function settle(): Promise<void> {
  for (let turn = 0; turn < 20; turn += 1) await new Promise((done) => setTimeout(done, 0));
}

// THE SENTENCES, WRITTEN OUT: reading them from the catalogue would make the test agree with the code.
// french-ok: the first words of the sentence of a server never set up
const NOT_CONFIGURED = "Aucun serveur Plex n'est configuré";
// french-ok: the first words of the unanswered request's sentence
const NO_ANSWER = "Le serveur n'a pas répondu";
const INVALID = "Identifiants invalides"; // french-ok: the refused credentials' sentence

beforeEach(async () => {
  vi.resetModules();
  await i18next.changeLanguage("fr");
  created = [];
  form = element();
  refusal = element();
  const login = element();
  vi.stubGlobal("document", {
    createElement: () => {
      const made = element();
      created.push(made);
      return made;
    },
    querySelector: (selector: string) => {
      if (selector === "#loginform") return form;
      if (selector === "#login") return login;
      if (selector === "#loginerr") return refusal;
      const named = /^\[data-part="([^"]+)"\]$/.exec(selector);
      return (named && created.find((one) => one.dataset.part === named[1])) || null;
    },
  });
  vi.stubGlobal("FormData", class {
    get(name: string): string | null {
      return { username: "owner@example.invalid", password: "a password" }[name] ?? null;
    }
  });
  vi.stubGlobal("window", {
    open: () => ({ location: { href: "" }, close: () => {} }),
    addEventListener: () => {},
    removeEventListener: () => {},
  });
});

afterEach(() => vi.unstubAllGlobals());

/**
 * Taps Plex's button over a network that answers its start once.
 *
 * @param status The start's status.
 * @param body Its body, when it carries one.
 */
async function tapPlex(status: number, body?: unknown): Promise<void> {
  vi.stubGlobal("fetch", async () => new Response(body === undefined ? "" : JSON.stringify(body), { status }));
  const { restGate } = await import("./gate");
  restGate(false);
  part("plex-submit").listeners.click(undefined);
  await settle();
}

describe("a 503 of the Plex door", () => {
  it("says no Plex server is configured when that is what the server answered, and opens the password", async () => {
    await tapPlex(503, { code: "plex.not_configured" });

    expect(part("plex-refusal").hidden).toBe(false);
    expect(part("plex-refusal").textContent).toContain(NOT_CONFIGURED);
    expect(part("plex-unreachable").hidden).toBe(true);
    expect(form.hidden).toBe(false);
  });

  it("keeps plex.tv down on its own line: the code that says « Plex does not answer » is that line", async () => {
    await tapPlex(503, { code: "plex.unreachable" });

    expect(part("plex-unreachable").hidden).toBe(false);
    expect(part("plex-refusal").hidden).toBe(true);
    expect(form.hidden).toBe(false);
  });

  it("says Plex does not answer when the 503 carries no code the interface words", async () => {
    await tapPlex(503);

    expect(part("plex-unreachable").hidden).toBe(false);
    expect(form.hidden).toBe(false);
  });
});

describe("the password door over a server error", () => {
  /**
   * Submits the password form over a network that answers once.
   *
   * @param answer What the network answers.
   */
  async function submit(answer: Response): Promise<void> {
    vi.stubGlobal("fetch", async () => answer);
    const { installGate } = await import("./gate");
    installGate(() => {});
    form.listeners.submit({ preventDefault: () => {}, currentTarget: form });
    await settle();
  }

  it("says the server did not answer for a proxy's 502 with no coded body, never « bad credentials »", async () => {
    await submit(new Response("<html>Bad Gateway</html>", { status: 502 }));

    expect(refusal.textContent).toContain(NO_ANSWER);
    expect(refusal.textContent).not.toContain(INVALID);
  });

  it("still says a coded refusal of the server by its code", async () => {
    await submit(new Response(JSON.stringify({ code: "auth.refused" }), { status: 401 }));

    expect(refusal.textContent).not.toContain(NO_ANSWER);
  });
});

// Rehearsal of 2026-12-27: the button kept its words, enabled, while the server was slow, and a second tap asked a
// second PIN and opened a second page.
describe("Plex's button, while the sign-in is asked", () => {
  it("is off with its words, asks once, and is given back by the way out", async () => {
    let asked = 0;
    let answer: (response: Response) => void = () => {};
    vi.stubGlobal("fetch", () => {
      asked += 1;
      return new Promise<Response>((resolve) => { answer = resolve; });
    });
    const { restGate } = await import("./gate");
    restGate(false);
    const button = part("plex-submit");
    const offered = button.textContent;

    button.listeners.click(undefined);
    button.listeners.click(undefined);

    expect(asked).toBe(1);
    expect(button.disabled).toBe(true);
    expect(button.textContent).toBe(i18next.t("screens.gate.plexConnecting"));
    expect(button.textContent).not.toBe(offered);

    // IT STAYS OFF WHILE THE PIN IS UNCLAIMED, and « Annuler » gives it back.
    answer(new Response(JSON.stringify({ pinId: 1, signInUrl: "https://example.invalid" }), { status: 200 }));
    await settle();
    expect(button.disabled).toBe(true);
    part("plex-cancel").listeners.click(undefined);
    expect(button.disabled).toBe(false);
    expect(button.textContent).toBe(offered);
  });

  it("is given back by a refusal, so the sign-in can be asked again", async () => {
    await tapPlex(429, { code: "auth.rate_limited" });

    expect(part("plex-submit").disabled).toBe(false);
    expect(part("plex-submit").textContent).toBe(i18next.t("screens.gate.plex"));
  });
});
