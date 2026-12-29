// Signing out ends the session where it lives: v1's.
//
// WHAT MAKES THIS NON-VACUOUS. The design host's door is v1's session, and the
// host no longer has a `/logout` of its own: a sign-out that still asked for it
// would answer on screen and leave the real session open — the next reload would
// walk straight back in. The act is driven as a person drives it, over a
// recording `fetch`, and reads what left: v1's `POST /api/v1/auth/logout`, and
// nothing at `/logout`. And the sign-in page it lands on speaks the browser's
// language, not the last account's (before sign-in, the browser's), and keeps it
// while the frame behind the gate goes on reading the same account — or a late
// answer of it arrives. A session LOST under the interface (a read answered 401)
// lands the gate in that language too.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// THE OUTBOX'S STORAGE IS NOT WHAT IS READ HERE: forgetting it needs a database
// the stand-in document does not hold.
// THE FRAME IS NOT WHAT IS READ HERE: the gate the entry installs lands pages the
// stand-in document does not hold, and loading the frame loads every surface.
vi.mock("./frame-verbs", () => ({ landSignedIn: () => {} }));
vi.mock("./navigation", () => ({ entryPageFor: () => "" }));
vi.mock("./outbox", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./outbox")>()),
  forgetOutbox: async () => {},
}));

let sent: { path: string; method: string }[];
// EVERY CHANNEL A CASE OPENS IS CLOSED AFTER IT: an entry installed earlier would hear the next case's sign-out.
const channels: BroadcastChannel[] = [];
const Channel = BroadcastChannel;

beforeEach(async () => {
  sent = [];
  vi.stubGlobal("BroadcastChannel", class extends Channel {
    constructor(name: string) {
      super(name);
      channels.push(this);
    }
  });
  // THE PANEL DOOR a sign-out closes first, filled the way the frame fills it.
  const doors = await import("../lib/shell-doors");
  doors.fillPanelDoor({ close: () => {} } as never);
  vi.stubGlobal("document", { querySelector: () => null });
  vi.stubGlobal("window", { addEventListener: () => {}, matchMedia: () => ({ matches: false }) });
  vi.stubGlobal("location", { pathname: "/media", search: "" });
  vi.stubGlobal("fetch", async (path: string, options: RequestInit = {}) => {
    sent.push({ path, method: options.method ?? "GET" });
    return new Response("{}", { status: 200 });
  });
});

afterEach(() => {
  channels.splice(0).forEach((one) => one.close());
  vi.unstubAllGlobals();
  vi.resetModules();
});

describe("signOut", () => {
  it("is in flight from its tap, and a second tap ends nothing twice", async () => {
    const { signOut } = await import("./entry");
    const { flightOf } = await import("../lib/acts-in-flight");

    const first = signOut();
    expect(flightOf("signout")).toBeDefined();
    await Promise.all([first, signOut()]);

    expect(sent).toEqual([{ path: "/api/v1/auth/logout", method: "POST" }]);
    expect(flightOf("signout")).toBeUndefined();
  });

  // Dev, 2026-12-26: on a slow network the avatar's panel closed and nothing said a sign-out was under way.
  it("says it is under way for as long as the network takes, and not once it is over", async () => {
    const doors = await import("../lib/shell-doors");
    const { default: i18next } = await import("../i18n");
    const said: { shown: boolean; message: { message: string; standing?: boolean } | null } = { shown: false, message: null };
    doors.fillToastDoor({
      show: (message: never) => void Object.assign(said, { shown: true, message }),
      hide: () => void Object.assign(said, { shown: false }),
      read: () => said,
    } as never);
    let answer: (response: Response) => void = () => undefined;
    vi.stubGlobal("fetch", () => new Promise((resolve) => { answer = resolve as never; }));
    const { signOut } = await import("./entry");

    const leaving = signOut();
    expect(said).toMatchObject({ shown: true, message: { message: i18next.t("screens.accountPage.signingOut"), standing: true } });

    vi.stubGlobal("fetch", async () => new Response("{}", { status: 200 }));
    await vi.waitFor(() => answer(new Response("{}", { status: 200 })));
    await leaving;
    expect(said.shown).toBe(false);
  });

  it("asks v1 to end the session, and the host for no route of its own", async () => {
    const { signOut } = await import("./entry");
    await signOut();
    expect(sent).toEqual([{ path: "/api/v1/auth/logout", method: "POST" }]);
  });

  it("drops what a screen held unsaved: it is not the next session's to save", async () => {
    const drafts = await import("../lib/screen-draft");
    drafts.sayDrawn("/quality/tvdb:42", { nameKey: "screens.profile.name", waiting: 1, save: async () => true });
    expect(drafts.draftsHeld("/quality/tvdb:42")).not.toBeNull();

    const { signOut } = await import("./entry");
    await signOut();

    expect(drafts.draftsHeld("/quality/tvdb:42")).toBeNull();
  });

  it("gives the sign-in page the browser's language, and a surface reading the account again does not take it back", async () => {
    vi.stubGlobal("navigator", { languages: ["en-US"] });
    const { QueryClient, QueryObserver } = await import("@tanstack/react-query");
    const { accountQuery, followAccountLanguage } = await import("../lib/account");
    const { default: i18next } = await import("../i18n");
    const client = new QueryClient();
    followAccountLanguage(client);
    client.setQueryData(accountQuery.queryKey, { language: "fr" });
    expect(i18next.language).toBe("fr");

    const { signOut } = await import("./entry");
    await signOut();
    expect(i18next.language).toBe("en");

    // A SURFACE MOUNTING behind the gate over the same, unchanged answer.
    new QueryObserver(client, { queryKey: accountQuery.queryKey, enabled: false }).subscribe(() => {});
    expect(i18next.language).toBe("en");
  });

  it("keeps the browser's language when a late answer of the account arrives after it", async () => {
    vi.stubGlobal("navigator", { languages: ["en-US"] });
    const { QueryClient } = await import("@tanstack/react-query");
    const { accountQuery, followAccountLanguage } = await import("../lib/account");
    const { default: i18next } = await import("../i18n");
    const client = new QueryClient();
    followAccountLanguage(client);
    client.setQueryData(accountQuery.queryKey, { id: 1, language: "fr" });

    const { signOut } = await import("./entry");
    await signOut();
    // A `/auth/me` asked before the sign-out, answered after it — a DIFFERENT
    // object, so the follower sees the entry move.
    client.setQueryData(accountQuery.queryKey, { id: 1, language: "fr", name: "late" });
    expect(i18next.language).toBe("en");
  });

  it("follows the next account once its sign-in lands", async () => {
    vi.stubGlobal("navigator", { languages: ["en-US"] });
    const { QueryClient } = await import("@tanstack/react-query");
    const { accountQuery, followAccountLanguage, followTheSignedIn } = await import("../lib/account");
    const { default: i18next } = await import("../i18n");
    const client = new QueryClient();
    followAccountLanguage(client);
    const { signOut } = await import("./entry");
    await signOut();
    expect(i18next.language).toBe("en");

    followTheSignedIn();
    client.setQueryData(accountQuery.queryKey, { id: 2, language: "fr" });
    expect(i18next.language).toBe("fr");
  });

  it("keeps which account's notifications this browser held, to register it again at its next sign-in", async () => {
    const held = new Map([["tm-push-registered", "account-1"]]);
    vi.stubGlobal("localStorage", {
      getItem: (key: string) => held.get(key) ?? null,
      setItem: (key: string, value: string) => void held.set(key, value),
      removeItem: (key: string) => void held.delete(key),
    });
    const { signOut } = await import("./entry");
    await signOut();
    expect(held.get("tm-push-signed-out")).toBe("account-1");
  });

  it("goes on to the sign-in screen when v1 does not answer", async () => {
    vi.stubGlobal("fetch", async () => {
      throw new TypeError("network down");
    });
    const { signOut } = await import("./entry");
    await expect(signOut()).resolves.toBeUndefined();
  });
});

describe("signOut tells the truth about the device and the server", () => {
  /** The gate's own stand-in, so the line the sign-out says can be read back. */
  function stubGate(): { text: () => string | undefined } {
    const lines: { dataset: Record<string, string>; textContent: string; hidden: boolean }[] = [];
    vi.stubGlobal("document", {
      querySelector: (selector: string) =>
        selector === "#login" ? { hidden: true, insertBefore: (line: never) => lines.push(line) }
          : selector === '[data-part="login/plex"]' ? {}
          : selector === "#loginform" ? { hidden: true, reset: () => {} }
          : selector === '[data-part="login/reason"]' ? (lines[0] ?? null)
          : null,
      createElement: () => ({
        dataset: {}, className: "", textContent: "", hidden: true, setAttribute: () => {}, remove: () => {}, addEventListener: () => {},
      }),
    });
    return { text: () => (lines[0]?.hidden === false ? lines[0].textContent : undefined) };
  }

  it("takes this device's push away before the logout leaves", async () => {
    const order: string[] = [];
    vi.doMock("../features/account/push-device", async (importOriginal) => ({
      ...(await importOriginal<typeof import("../features/account/push-device")>()),
      revokeThisDevice: async () => void order.push("revoke"),
    }));
    vi.stubGlobal("fetch", async (path: string) => {
      order.push(path);
      return new Response("{}", { status: 200 });
    });
    const { signOut } = await import("./entry");
    await signOut();
    expect(order).toEqual(["revoke", "/api/v1/auth/logout"]);
  });

  it("sends the logout again once when the network drops it, and says nothing when the second one lands", async () => {
    const gate = stubGate();
    let attempts = 0;
    vi.stubGlobal("fetch", async () => {
      attempts += 1;
      if (attempts === 1) throw new TypeError("Load failed");
      return new Response("{}", { status: 200 });
    });
    const { signOut } = await import("./entry");
    await signOut();
    expect(attempts).toBe(2);
    expect(gate.text()).toBeUndefined();
  });

  /**
   * A sign-out whose logout answers as told, each request kept with the init it left with.
   *
   * @param answer What each attempt does, in order; the last one repeats.
   * @returns The attempts made and the line the gate says.
   */
  async function signedOutWith(...answer: (number | "network")[]) {
    const gate = stubGate();
    const attempts: RequestInit[] = [];
    vi.stubGlobal("fetch", async (_path: string, init: RequestInit = {}) => {
      attempts.push(init);
      const outcome = answer[Math.min(attempts.length, answer.length) - 1];
      if (outcome === "network") throw new TypeError("Load failed");
      return new Response("{}", { status: outcome });
    });
    const { signOut } = await import("./entry");
    await signOut();
    return { attempts, said: gate.text() };
  }

  it("asks for the logout as a POST that outlives the page", async () => {
    const { attempts } = await signedOutWith(200);
    expect(attempts).toHaveLength(1);
    expect(attempts[0].method).toBe("POST");
    expect(attempts[0].keepalive).toBe(true);
  });

  it("keeps the keepalive on the second attempt too", async () => {
    const { attempts } = await signedOutWith("network", 200);
    expect(attempts.map((init) => init.keepalive)).toEqual([true, true]);
  });

  it("reads a 401 as the session already ended: one attempt, nothing said", async () => {
    const { attempts, said } = await signedOutWith(401);
    expect(attempts).toHaveLength(1);
    expect(said).toBeUndefined();
  });

  it.each([403, 500])("sends the logout once when the server answers %i, and says it is not confirmed", async (status) => {
    const { attempts, said } = await signedOutWith(status);
    expect(attempts).toHaveLength(1);
    const { default: FR } = await import("../i18n/fr.json");
    expect(said).toBe(FR.screens.gate.reasonSignOutUnconfirmed);
  });

  it("sends the logout exactly twice when the network drops it both times, and says it is not confirmed", async () => {
    const { attempts, said } = await signedOutWith("network");
    expect(attempts).toHaveLength(2);
    const { default: FR } = await import("../i18n/fr.json");
    expect(said).toBe(FR.screens.gate.reasonSignOutUnconfirmed);
  });

  it.each([
    ["the network drops both attempts", async () => { throw new TypeError("Load failed"); }],
    ["the server refuses it", async () => new Response("{}", { status: 500 })],
  ])("still shows the sign-in page but says the session may be open when %s", async (_case, answer) => {
    const gate = stubGate();
    vi.stubGlobal("fetch", answer);
    const { signOut } = await import("./entry");
    await signOut();
    const { default: FR } = await import("../i18n/fr.json");
    expect(gate.text()).toBe(FR.screens.gate.reasonSignOutUnconfirmed);
  });
});

// The sign-in page said « Votre session est peut-être encore ouverte », and offered nothing to do about it (2026-12-29).
describe("a sign-out the server did not confirm", () => {
  type Built = {
    dataset: Record<string, string>; textContent: string; hidden: boolean; disabled: boolean; tapped: () => void;
  };

  /**
   * Signs out over a server that answers as told, on a gate whose built parts can be read and tapped.
   *
   * @param statuses What each logout answers, in order.
   * @returns The line and the retry as they stand, and the logouts sent.
   */
  async function refusedSignOut(...statuses: number[]) {
    const built: Built[] = [];
    const at = (part: string) => built.find((one) => one.dataset.part === part) ?? null;
    const part = (selector: string) => /^\[data-part="(.+)"\]$/.exec(selector)?.[1];
    vi.stubGlobal("document", {
      querySelector: (selector: string) => selector === "#login" ? { hidden: false, insertBefore: (one: never) => built.push(one) }
        : selector === '[data-part="login/plex"]' ? {} : at(part(selector) ?? ""),
      querySelectorAll: () => [], addEventListener: () => {},
      createElement: () => {
        const one = { dataset: {}, className: "", textContent: "", hidden: false, disabled: false, setAttribute: () => {},
          tapped: () => undefined, addEventListener: (_: string, heard: () => void) => { one.tapped = heard; } } as unknown as Built;
        return one;
      },
    });
    const logouts: string[] = [];
    vi.stubGlobal("fetch", async (path: string) => {
      logouts.push(path);
      await new Promise((resume) => setTimeout(resume, 5));
      return new Response("{}", { status: statuses[Math.min(logouts.length, statuses.length) - 1] });
    });
    const { installEntry, signOut } = await import("./entry");
    installEntry();
    await signOut();
    const { default: FR } = await import("../i18n/fr.json");
    return { line: () => at("login/reason")!, retry: () => at("login/signout-retry"), logouts, words: FR.screens.gate };
  }

  it("is asked again from the sign-in page, says it is taken, and says the session closed", async () => {
    const { line, retry, logouts, words } = await refusedSignOut(500, 200);
    expect(retry()).toMatchObject({ hidden: false, disabled: false, textContent: words.retrySignOut });

    retry()!.tapped();
    retry()!.tapped();
    expect(retry()).toMatchObject({ hidden: false, disabled: true, textContent: words.retryingSignOut });

    await vi.waitFor(() => expect(line().textContent).toBe(words.reasonSignOutDone));
    expect(retry()!.hidden).toBe(true);
    expect(logouts).toEqual(["/api/v1/auth/logout", "/api/v1/auth/logout"]);
  });

  it("says it is still not confirmed, and is offered again", async () => {
    const { line, retry, words } = await refusedSignOut(500);
    retry()!.tapped();
    await vi.waitFor(() => expect(line().textContent).toBe(words.reasonSignOutStill));
    expect(retry()).toMatchObject({ hidden: false, disabled: false, textContent: words.retrySignOut });
  });

  it("offers nothing to try again once the server confirmed it", async () => {
    const { retry } = await refusedSignOut(200);
    expect(retry()?.hidden ?? true).toBe(true);
  });

  it("goes from the other tabs too once one of them closed the session", async () => {
    const { line, retry, words } = await refusedSignOut(500);
    new BroadcastChannel("tm-session").postMessage("confirmed");
    await vi.waitFor(() => expect(line().textContent).toBe(words.reasonSignOutDone));
    expect(retry()!.hidden).toBe(true);
  });
});

describe("a session lost under the interface", () => {
  it("lands the gate in the browser's language, and a late answer of the account does not take it back", async () => {
    vi.stubGlobal("navigator", { languages: ["en-US"] });
    const { QueryClient } = await import("@tanstack/react-query");
    const { accountQuery, followAccountLanguage } = await import("../lib/account");
    const { read } = await import("../lib/query-client");
    const { default: i18next } = await import("../i18n");
    const client = new QueryClient();
    followAccountLanguage(client);
    client.setQueryData(accountQuery.queryKey, { id: 1, language: "fr" });
    expect(i18next.language).toBe("fr");

    // THE ENTRY INSTALLS WHAT LANDING IS, as the frame does; then a read answers
    // 401 — an expiry, an Admin's cut, a sign-out in another tab.
    const { installEntry } = await import("./entry");
    installEntry();
    vi.stubGlobal("fetch", async () => new Response(JSON.stringify({ code: "auth.required" }), { status: 401 }));
    await read("/api/v1/library").catch(() => undefined);
    expect(i18next.language).toBe("en");

    client.setQueryData(accountQuery.queryKey, { id: 1, language: "fr", name: "late" });
    expect(i18next.language).toBe("en");
  });
});

// Dev, 2026-12-29: signed out in one tab, the other said « Votre session n'est plus valide… », then « Session expirée ».
describe("a sign-out asked for in another tab", () => {
  /** Another tab of the browser, and what it hears. */
  function otherTab(): { tell: (news: string) => void; heard: string[] } {
    const channel = new BroadcastChannel("tm-session");
    const heard: string[] = [];
    channel.addEventListener("message", ({ data }) => heard.push(data));
    return { tell: (news) => channel.postMessage(news), heard };
  }

  /** Installs the entry over a gate, and answers how the gate stands. */
  async function installed(): Promise<{ up: () => boolean; reason: () => string | undefined }> {
    const gate = { hidden: true, insertBefore: (line: never) => lines.push(line) };
    const lines: { textContent: string; hidden: boolean }[] = [];
    vi.stubGlobal("document", {
      querySelector: (selector: string) => selector === "#login" ? gate
        : selector === '[data-part="login/plex"]' ? {} : selector === '[data-part="login/reason"]' ? (lines[0] ?? null) : null,
      querySelectorAll: () => [], addEventListener: () => {},
      createElement: () => ({
        dataset: {}, className: "", textContent: "", hidden: true, setAttribute: () => {}, addEventListener: () => {},
      }),
    });
    const { installEntry } = await import("./entry");
    installEntry();
    return { up: () => !gate.hidden, reason: () => (lines[0]?.hidden === false ? lines[0].textContent : undefined) };
  }

  it("lands on the sign-in page with no reason, its held choice sent and its draft gone, and asks nothing", async () => {
    const drafts = await import("../lib/screen-draft");
    drafts.sayDrawn("/quality/tvdb:42", { nameKey: "screens.profile.name", waiting: 1, save: async () => true });
    const { createHeldActions } = await import("../lib/held-actions");
    const { read } = await import("../lib/query-client");
    vi.stubGlobal("window", { ...window, setTimeout, clearTimeout });
    const gate = await installed();
    const wasUp: boolean[] = [];
    createHeldActions(60_000).hold({ key: "a", scope: "", send: async () => void wasUp.push(gate.up()),
      drop: () => {}, putBack: () => {}, drawAgain: () => {} });

    otherTab().tell("signing-out");
    await vi.waitFor(() => expect(gate.up()).toBe(true));
    vi.stubGlobal("fetch", async () => new Response(JSON.stringify({ code: "auth.required" }), { status: 401 }));
    await read("/api/v1/library").catch(() => undefined);
    await new Promise((resume) => setTimeout(resume, 20));

    expect(wasUp).toEqual([false]);
    expect(drafts.draftsHeld("/quality/tvdb:42")).toBeNull();
    expect(gate.reason()).toBeUndefined();
    expect(sent).toEqual([]);
  });

  it("says the session may still be open, when the tab that asked could not confirm its end", async () => {
    const gate = await installed();
    const other = otherTab();
    other.tell("signing-out");
    other.tell("unconfirmed");
    const { default: FR } = await import("../i18n/fr.json");
    await vi.waitFor(() => expect(gate.reason()).toBe(FR.screens.gate.reasonSignOutUnconfirmed));
  });

  it("is told before the session ends, and only by the tab where it was asked", async () => {
    const other = otherTab();
    const { signOut } = await import("./entry");
    await signOut();
    await vi.waitFor(() => expect(other.heard).toEqual(["signing-out"]));
  });

  it("still says a session that ended by itself, once somebody signed in again", async () => {
    const gate = await installed();
    const { hideSignIn } = await import("./entry");
    const { read } = await import("../lib/query-client");
    otherTab().tell("signing-out");
    await vi.waitFor(() => expect(gate.up()).toBe(true));
    hideSignIn(true);
    vi.stubGlobal("fetch", async () => new Response(JSON.stringify({ code: "auth.required" }), { status: 401 }));
    await read("/api/v1/library").catch(() => undefined);
    const { default: FR } = await import("../i18n/fr.json");
    await vi.waitFor(() => expect(gate.reason()).toBe(FR.screens.gate.reasonExpired));
  });
});
