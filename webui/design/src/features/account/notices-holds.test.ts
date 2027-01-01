// « Avis » says what the list holds: sign-ins and the machine's alerts, never the other pushes.
//
// THE LIST WAS READ AS THE NOTIFICATIONS' HISTORY. The server writes a notice for a sign-in
// (`app/accounts/sign_in_notice.py`), for a refused boot (`app/accounts/system_notice.py`) and for every
// `system.*` push it sends (`app/notifications/push_events.py`): a push about an acquisition or a tracker is sent
// and never listed. The section says so, whatever the list's state, in both languages.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import EN from "../../i18n/en.json";
import FR from "../../i18n/fr.json";

const held = vi.hoisted(() => ({ notices: undefined as object | undefined, rights: [] as string[] }));

vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({
    known: true, forbidden: [], holds: (right: string) => held.rights.includes(right),
    holdsAny: (rights: readonly string[]) => rights.some((right) => held.rights.includes(right)),
  }),
}));

vi.mock("@tanstack/react-query", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@tanstack/react-query")>()),
  // THE NOTICES ALONE ARE ANSWERED: the account and the machine's facts are not read here.
  useQuery: ({ queryKey }: { queryKey: string[] }) => ({ data: queryKey[0] === "/api/v1/notices" ? held.notices : undefined, isError: false, isPending: false, error: null, refetch: vi.fn() }),
}));

/** The notices block, as markup. */
async function block(): Promise<string> {
  await i18next.changeLanguage("fr");
  const { NoticesList } = await import("./sessions-section");
  return renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(NoticesList, { landed: true })))
    .replaceAll("&#x27;", "'");
}

const SAID = FR.screens.accountPage.sessions.notices.holds;

describe("the notices section", () => {
  it.each([
    ["while it is read", undefined],
    ["empty", { notices: [] }],
  ])("says what the list holds, %s", async (_state, notices) => {
    Object.assign(held, { notices, rights: ["library.read", "acquisition.follow", "system.view"] });
    const html = await block();
    expect(html).toContain('data-part="profile/notices-holds"');
    for (const sentence of Object.values(SAID)) expect(html).toContain(sentence);
  });

  it("tells an account that only reads the library of its sign-ins alone", async () => {
    Object.assign(held, { notices: { notices: [] }, rights: ["library.read"] });
    const html = await block();
    expect(html).toContain(SAID.signIns);
    for (const sentence of [SAID.machine, SAID.replaced, SAID.elsewhere]) expect(html).not.toContain(sentence);
  });

  it("names the machine's alerts to those who see « Système » alone", async () => {
    Object.assign(held, { notices: { notices: [] }, rights: ["library.read", "acquisition.follow"] });
    const html = await block();
    expect(html).toContain(SAID.replaced);
    expect(html).toContain(SAID.elsewhere);
    expect(html).not.toContain(SAID.machine);
  });

  it("names the sign-ins and the machine's alerts it keeps, and the pushes it does not, in both languages", () => {
    const english = EN.screens.accountPage.sessions.notices.holds;
    expect(SAID.machine).toContain("alertes de la machine"); // french-ok: the catalogue's words
    expect(english.machine).toContain("machine's alerts");
    expect(SAID.signIns).toContain("connexions"); // french-ok: the catalogue's word
    expect(SAID.elsewhere).toContain("n'y sont pas listées"); // french-ok: the catalogue's words
    expect(english.elsewhere).toContain("not listed");
  });
});
