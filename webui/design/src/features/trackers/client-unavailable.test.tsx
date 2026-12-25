// The « Torrents » tab over a download client that does not answer (review 1042 r1, finding 5):
// `readDownloads` answers `clientAvailable: false` and no entry, and the tab says so —
// never « nothing in progress », which is a client that answered with nothing (NE-DOIT-PAS-5).
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";

const held = vi.hoisted(() => ({ clientAvailable: false, clientOff: false }));

/** An answered read carrying *data*. */
const answered = (data: unknown) => ({
  isError: false, isPending: false, isFetching: false, isPlaceholderData: false, data, error: null, refetch: vi.fn(),
});
vi.mock("@tanstack/react-query", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@tanstack/react-query")>()),
  useQuery: (options: { queryKey: readonly unknown[] }) => {
    const address = String(options.queryKey[0]);
    if (address.endsWith("/acquisition/downloads")) {
      return answered({
        clientAvailable: held.clientAvailable, clientOff: held.clientOff, downloads: [], crossSeedQuota: { used: 0, perDay: 1, delaySeconds: 1 },
      });
    }
    return answered(address.endsWith("/acquisition/obligations") ? { items: [] } : []);
  },
}));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  useServerStateVersion: () => 0,
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "" }),
  useStoreContent: () => 0,
}));

/**
 * The tab's visible text, in French.
 *
 * @returns The text, whitespace folded.
 */
async function tabText(): Promise<string> {
  await i18next.changeLanguage("fr");
  const { TorrentsTab } = await import("./torrents-tab");
  const html = renderToStaticMarkup(
    createElement(QueryClientProvider, { client: new QueryClient() }, createElement(TorrentsTab)),
  );
  return html.replace(/<[^>]*>/g, "").replace(/&#x27;/g, "'").replace(/\s+/g, " ");
}

// THE SENTENCES, WRITTEN OUT: reading them from the catalogue would make the test agree with the code.
const UNAVAILABLE = "qBittorrent ne répond pas."; // french-ok: the sentence the tab must show
const NOTHING = "Rien en cours sur aucun tracker."; // french-ok: the empty sentence it must NOT show
const OFF = "Le client de torrents est désactivé ou n'est pas configuré."; // french-ok: the sentence for a client off

describe("the Torrents tab over a download client that does not answer", () => {
  it("says the client does not answer, never that nothing is in progress", async () => {
    Object.assign(held, { clientAvailable: false, clientOff: false });
    const text = await tabText();

    expect(text).toContain(UNAVAILABLE);
    expect(text).not.toContain(NOTHING);
  });

  it("says nothing is in progress when the client answered with nothing", async () => {
    Object.assign(held, { clientAvailable: true, clientOff: false });
    const text = await tabText();

    expect(text).toContain(NOTHING);
    expect(text).not.toContain(UNAVAILABLE);
  });

  it("says the client is switched off, not that it does not answer, when the configuration turned it off", async () => {
    Object.assign(held, { clientAvailable: false, clientOff: true });
    const text = await tabText();

    expect(text).toContain(OFF);
    expect(text).not.toContain(UNAVAILABLE);
  });
});
