// « Appareils connectés » says what the server knows of a session's use (preprod reading of 2026-12-26).
//
// « Cet appareil — Dernière activité 02 h 03 » stood at the sign-in time after fifteen minutes of use: the instant
// served is the session's last token renewal, written at most once an hour, never its last request. The device
// in hand is in use now, and another device's instant is an approximate one.
//
// WHAT MAKES THIS NON-VACUOUS. The section is rendered over a current session and another one, and each row's own
// text is read: the current row must carry no instant, the other one must say its instant is approximate.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import i18next from "i18next";
import "../../i18n";
import { WORDS } from "./session-end";
import { SESSIONS_KEY } from "../../lib/query-keys";

// No end is under way: the store of endings is a browser one, with no server snapshot to render from.
vi.mock("./session-end", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./session-end")>()),
  useEndings: () => ({}),
}));

const { NoticesList, SessionsSection } = await import("./sessions-section");

await i18next.changeLanguage("fr");

/** The text of each drawn session row, in order. */
function rows(): string[] {
  const client = new QueryClient();
  client.setQueryData(SESSIONS_KEY, { sessions: [
    { id: 1, current: true, device: "Tablet One", lastSeenAt: 1_800_000_000 },
    { id: 2, current: false, device: "Reader One", lastSeenAt: 1_800_000_000 },
  ] });
  const html = renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(SessionsSection, { still: true, landed: true })));
  return html.split('data-part="profile/session"').slice(1).map((row) => row.replace(/<[^>]+>/g, " "));
}

describe("a session's last use", () => {
  it("says the device in hand is in use now, never an instant an hour old", () => {
    const [current] = rows();
    expect(current).toContain(i18next.t(`${WORDS}.inUse`));
    expect(current).not.toContain("Dernière activité"); // french-ok: the words it must not draw
  });

  it("says another device's instant is approximate", () => {
    const [, other] = rows();
    expect(other).toContain("Dernière activité vers "); // french-ok: the rendered words
    expect(other).not.toContain(i18next.t(`${WORDS}.inUse`));
  });
});

describe("an account signed in on many devices", () => {
  /** The section over the device in hand and others, the last of the list the last used. */
  function drawnOver(others: number): string {
    const client = new QueryClient();
    client.setQueryData(SESSIONS_KEY, { sessions: [
      ...Array.from({ length: others }, (_, at) => ({ id: at + 2, current: false, device: `Reader ${at + 1}`, lastSeenAt: 1_800_000_000 + at })),
      { id: 1, current: true, device: "Tablet One", lastSeenAt: 1_800_000_000 },
    ] });
    return renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(SessionsSection, { still: true, landed: true })));
  }

  it("shows the device in hand and the three last used, and folds the rest, each still ended from there", () => {
    const [shown, folded] = drawnOver(65).split('data-part="profile/sessions-fold"');
    expect([...shown.matchAll(/(Tablet One|Reader \d+)</g)].map((one) => one[1])).toEqual(["Tablet One", "Reader 65", "Reader 64", "Reader 63"]);
    expect(folded).toContain(i18next.t(`${WORDS}.seeOthers`, { count: 62 }));
    expect(folded.match(/data-part="profile\/session-end"/g)).toHaveLength(62);
  });

  it("folds nothing where the fold would hold a single device", () => {
    expect(drawnOver(4)).not.toContain('data-part="profile/sessions-fold"');
    expect(drawnOver(4).match(/data-part="profile\/session-end"/g)).toHaveLength(4);
  });
});

describe("a notice of a state that ended since", () => {
  /**
   * The notices' markup, over a refused start of the engine and an engine that answers now.
   *
   * @param role The account's role.
   * @returns The markup.
   */
  function drawn(role: { kind: string; rights: string[] }): string {
    const client = new QueryClient();
    client.setQueryData(["/api/v1/auth/me"], { id: "one", role: { id: "one", ...role }, forbiddenWrites: [] });
    client.setQueryData(["/api/v1/notices"], { notices: [{ id: 1, code: "system.supervisor.boot_refused", params: {}, createdAt: 1_700_000_000 }] });
    client.setQueryData(["/api/v1/system/services"], [{ id: "supervisor", state: "reachable", since: null, checkedAt: 1_700_000_060 }]);
    return renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(NoticesList, { landed: true })));
  }

  it("says that it ended under its date", () => {
    const html = drawn({ kind: "ordinary", rights: ["system.view"] });
    expect(html).toContain('data-part="profile/notice-ended"');
    expect(html).toContain(i18next.t("noticeEnded.system_supervisor_boot_refused"));
  });

  it("says nothing of the machine to an account that may not see it", () => {
    expect(drawn({ kind: "ordinary", rights: [] })).not.toContain('data-part="profile/notice-ended"');
  });
});

describe("the devices while they are being read", () => {
  it("keeps the room of the device in hand, as a placeholder", () => {
    const html = renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(SessionsSection, { still: true, landed: true })));
    expect(html.match(/data-part="profile\/session-awaited"/g)).toHaveLength(1);
    expect(html).toContain('data-part="profile/sessions-loading"');
    expect(html).not.toContain('data-part="profile/session"');
  });
});
