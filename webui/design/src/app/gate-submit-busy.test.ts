// « Se connecter » says at the tap that the sign-in is asked, and a second submit asks nothing twice.
//
// WHAT MAKES THIS NON-VACUOUS. The password form is submitted as a person does over a stand-in document and a
// network the test holds open: the button is read WHILE the request is out. It kept « Se connecter », enabled,
// so a slow server read as a press not taken and each further press sent the credentials again.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../i18n";

vi.mock("./frame-verbs", () => ({ landSignedIn: () => {} }));
vi.mock("./navigation", () => ({ entryPageFor: () => "" }));

/** One element of the stand-in document: what the gate reads and writes. */
type FakeElement = {
  hidden: boolean;
  disabled: boolean;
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
    disabled: false,
    textContent: "",
    listeners: {},
    setAttribute: (name: string, value: string) => { made[name] = value; },
    removeAttribute: (name: string) => { delete made[name]; },
    append: () => {},
    insertBefore: () => {},
    closest: () => null,
    querySelector: () => null,
    addEventListener: (type: string, listener: (event: unknown) => void) => { made.listeners[type] = listener; },
  };
  return made;
}

let form: FakeElement;
let button: FakeElement;
let asked: number;
/** How many times the form was emptied. */
let emptied: number;
let answer: (response: Response) => void;

/** Submits the password form. */
const submit = () => form.listeners.submit({ preventDefault: () => {}, currentTarget: form });
/** Lets every promise chained so far run. */
const settled = async () => { for (let turn = 0; turn < 20; turn += 1) await new Promise((done) => setTimeout(done, 0)); };

beforeEach(async () => {
  vi.resetModules();
  await i18next.changeLanguage("fr");
  form = element();
  button = element();
  button.textContent = i18next.t("screens.gate.submit");
  const login = element();
  emptied = 0;
  form.reset = () => { emptied += 1; };
  const refusal = element();
  asked = 0;
  vi.stubGlobal("document", {
    createElement: () => element(),
    querySelector: (selector: string) =>
      selector === "#loginform" ? form : selector === "#login" ? login : selector === "#loginerr" ? refusal
        : selector === '[data-part="login/submit"]' ? button : null,
  });
  vi.stubGlobal("FormData", class {
    get(name: string): string | null {
      return { username: "owner@example.invalid", password: "a password" }[name] ?? null;
    }
  });
  vi.stubGlobal("window", { addEventListener: () => {}, removeEventListener: () => {} });
  vi.stubGlobal("fetch", () => {
    asked += 1;
    return new Promise<Response>((resolve) => { answer = resolve; });
  });
  const { installGate } = await import("./gate");
  installGate(() => {});
});

afterEach(() => vi.unstubAllGlobals());

describe("the password door's button, while the sign-in is asked", () => {
  it("is off with its words, sends once, and is given back by a refusal", async () => {
    submit();
    submit();
    await settled();

    expect(asked).toBe(1);
    expect(i18next.exists("screens.gate.signingIn")).toBe(true);
    expect(button.disabled).toBe(true);
    expect(button.textContent).toBe(i18next.t("screens.gate.signingIn"));

    answer(new Response(JSON.stringify({ code: "auth.refused" }), { status: 401 }));
    await settled();
    expect(button.disabled).toBe(false);
    expect(button.textContent).toBe(i18next.t("screens.gate.submit"));
  });
});

// The form outlives the session it opened: hidden with the e-mail and the password still in it, it offered both to
// whoever held the phone at the next sign-out.
describe("what was typed in the password door", () => {
  it("is emptied once it signed in, and kept by a refusal, to be corrected", async () => {
    submit();
    await settled();
    answer(new Response(JSON.stringify({ code: "auth.refused" }), { status: 401 }));
    await settled();
    expect(emptied).toBe(0);

    submit();
    await settled();
    answer(new Response("{}", { status: 200 }));
    await settled();
    expect(emptied).toBe(1);
  });

  it("is emptied whenever the gate comes up, for a sign-out or a lost session as for a refusal", async () => {
    const { showSignIn } = await import("./entry");
    showSignIn(false, true);
    expect(emptied).toBe(1);
  });
});
