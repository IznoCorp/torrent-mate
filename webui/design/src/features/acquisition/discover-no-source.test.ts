// An empty Découvrir that cannot be refilled says so, and why (dev audit D25).
//
// « Aucune suggestion pour le moment » promises suggestions that no refresh could bring: no provider that
// recommends (Trakt) was able to run. The layer now says it on the deck's first page, and the empty mark
// names what each source lacks — in the interface's words, from the contract's codes — to who may read the
// configuration. Another account is told there is no source, and nothing of how it is set up.
import { QueryClient } from "@tanstack/react-query";
import i18next from "i18next";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Schemas } from "../../lib/contract-schemas";
import { scheduleInWords } from "../../lib/setting-words";
import { installSuggestionsLookup, loadMoreSuggestions, suggestionsQuery } from "./queries";

const account = vi.hoisted(() => ({ configures: true }));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  heldRights: () => ({ holds: () => account.configures }),
}));

vi.mock("../../lib/store-access", () => ({
  store: {
    read: () => ({ state: { sugGone: new Set<number>(), sugOrder: null } }),
    write: () => undefined,
    touch: () => undefined,
  },
  useUiState: () => ({ sugGone: new Set<number>(), sugOrder: null }),
}));

// THE FEED WIRES A RESIZE LISTENER WHEN IT LOADS: it is loaded once a window exists to hold it.
vi.hoisted(() => {
  (globalThis as { window?: unknown }).window = { addEventListener: () => undefined };
});
const { nothingLeftHTML } = await import("./discover-feed");

const UNAVAILABLE: Schemas["SuggestionsUnavailable"] = {
  reason: "no_source",
  sources: [{ provider: "trakt", secret: "TRAKT_CLIENT_ID", cause: "not_configured" }],
};

let client: QueryClient;

/**
 * Publishes a first page the layer answered, as the boot's lookup would hold it.
 *
 * @param page The page.
 */
function answered(page: Schemas["SuggestionPage"]): void {
  vi.stubGlobal("fetch", () => new Promise(() => undefined));
  installSuggestionsLookup(client);
  client.setQueryData(suggestionsQuery.queryKey, page as never);
}

beforeEach(() => {
  client = new QueryClient();
});

afterEach(() => {
  client.clear();
  vi.unstubAllGlobals();
});

describe("the empty reserve of a deck with no source", () => {
  it("names no source and no secret to who may not read the configuration", () => {
    answered({ suggestions: [], nextCursor: null, source: null, unavailable: UNAVAILABLE });
    account.configures = false;

    const html = nothingLeftHTML();
    account.configures = true;

    expect(html).toContain(i18next.t("discover.noSourceUnset"));
    expect(html).not.toContain('data-part="empty-state/source"');
  });

  it("names each source and what it lacks instead of promising suggestions « for now »", () => {
    answered({ suggestions: [], nextCursor: null, source: null, unavailable: UNAVAILABLE });

    const html = nothingLeftHTML();

    // THE SECRET IS NAMED BY RÉGLAGES' LABEL, the one the operator finds under « Secrets et accès ». Every
    // sentence is read from the interface's strings, never retyped here.
    expect(html).toContain(i18next.t("settings.secrets.TRAKT_CLIENT_ID"));
    expect(html).toContain(
      i18next.t("discover.noSourceCause.not_configured", {
        provider: i18next.t("settings.labels.trakt"),
        secret: i18next.t("settings.secrets.TRAKT_CLIENT_ID"),
        interpolation: { escapeValue: false },
      }),
    );
    expect(html).not.toContain(i18next.t("discover.emptyReserve"));
    expect(html).toContain('data-part="empty-state"');
    // WELL-FORMED: each line opens and closes as a paragraph, no stray list item left from an earlier shape.
    expect(html).not.toContain("</li>");
    expect(html.match(/<p/g)?.length).toBe(html.match(/<\/p>/g)?.length);
  });

  it("says why nothing can come and what fills it, over an empty library with nothing followed", () => {
    answered({
      suggestions: [], nextCursor: null, source: null, unavailable: { reason: "no_seed", sources: [] },
      refresh: { cron: "0 5 * * *" },
    });

    const html = nothingLeftHTML();

    expect(html).toContain(i18next.t("discover.noSeedRest"));
    expect(html).toContain(i18next.t("discover.noSeedNext"));
    expect(html).toContain(i18next.t("discover.about.rebuilt", { schedule: scheduleInWords("0 5 * * *") }));
    expect(html).not.toContain(i18next.t("discover.noSourceLead"));
  });

  it("keeps the plain sentence when the layer says nothing of a missing source", () => {
    answered({ suggestions: [], nextCursor: null, source: null });

    expect(nothingLeftHTML()).toContain(i18next.t("discover.emptyReserve"));
  });

  it("escapes what the layer names, as it escapes every value it prints", () => {
    answered({
      suggestions: [],
      nextCursor: null,
      source: null,
      unavailable: {
        reason: "no_source",
        sources: [{ provider: "<img src=x>", secret: "<script>x</script>", cause: "key_missing" }],
      },
    });

    const html = nothingLeftHTML();

    expect(html).not.toContain("<script>");
    expect(html).not.toContain("<img");
  });

  it("is still told after a later page was appended", async () => {
    answered({ suggestions: [], nextCursor: "deck-30", source: null, unavailable: UNAVAILABLE });
    vi.stubGlobal("fetch", async () => new Response(JSON.stringify({ suggestions: [], nextCursor: null, source: null }), {
      status: 200, headers: { "content-type": "application/json" },
    }));

    await loadMoreSuggestions();

    expect(client.getQueryData<Schemas["SuggestionPage"]>(suggestionsQuery.queryKey)?.unavailable).toEqual(UNAVAILABLE);
  });
});
