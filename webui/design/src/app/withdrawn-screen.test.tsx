// A right removed while a screen that has words for it is open says so; an address opened without the right still
// answers as one nobody serves.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

import i18next from "../i18n";

/** What each read of the account's rights answers, in turn; the last one stays. */
const account = vi.hoisted(() => ({ answers: [] as boolean[] }));

vi.mock("../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../lib/account")>()),
  useRights: () => {
    const held = account.answers.length > 1 ? account.answers.shift()! : account.answers[0]!;
    return { known: true, forbidden: [], holds: () => held, holdsAny: () => held };
  },
}));
vi.mock("../lib/store-access", () => ({ useUiState: () => ({ page: "play" }), useStoreContent: () => 0 }));
vi.mock("../lib/remote-offered", () => ({ useRemoteEverReady: () => true, remoteEverReady: () => true }));

// THE NAVIGATION TABLE LOADS EVERY PAGE, and one of them wires a `resize` listener as it loads.
vi.hoisted(() => {
  vi.stubGlobal("window", { addEventListener: () => undefined });
});
vi.stubGlobal("location", { pathname: "/playback/1" });

/** What the gate asked to be said of each withdrawal. */
const told = vi.hoisted(() => [] as unknown[]);
vi.mock("./withdrawal", () => ({ useWithdrawal: (_opens: unknown, saidInPlace: unknown) => { told.push(saidInPlace); } }));

const { gatedScreen } = await import("./screen-gate");
const { RemoteWithdrawn } = await import("../features/playback/remote-withdrawn");
const screen = () => createElement("div", { "data-part": "the/screen" });
const Gated = gatedScreen(() => "play", screen, ["playback.command"], RemoteWithdrawn);
const drawn = () => renderToStaticMarkup(createElement(Gated));

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("a screen open when its right is removed", () => {
  it("says the right was removed", () => {
    // Held as the screen is first drawn, removed at the next reading.
    account.answers = [true, false];
    const html = drawn();
    expect(html).toContain('data-part="remote/withdrawn"');
    expect(html).toContain("La télécommande n&#x27;est plus ouverte à votre compte"); // french-ok: rendered copy
    expect(html).not.toContain("the/screen");
  });

  it("never says it to an account that arrives without the right", () => {
    account.answers = [false];
    const html = drawn();
    expect(html).toContain(i18next.t("screens.notFound.title"));
    expect(html).not.toContain("remote/withdrawn");
  });

  it("is drawn as usual while the right is held", () => {
    account.answers = [true];
    expect(drawn()).toContain("the/screen");
  });

  it("is said once: by the screen that has words for it, by a message for the others", () => {
    account.answers = [true];
    told.length = 0;
    drawn();
    renderToStaticMarkup(createElement(gatedScreen(() => "play", screen, ["playback.command"])));
    expect([...new Set(told)]).toEqual([true, false]);
  });
});
