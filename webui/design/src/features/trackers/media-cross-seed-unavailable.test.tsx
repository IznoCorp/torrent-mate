// The media sheet's cross-seed block over a download client that does not answer:
// `readMediaCrossSeed` is refused 503 `download.client_unavailable`, and the block
// says so — never nothing, which reads as a medium no torrent carries (NE-DOIT-PAS-5).
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { MediaCrossSeed } from "./media-cross-seed";

const held = vi.hoisted(() => ({
  error: null as unknown, data: undefined as unknown, sees: true, clientOff: false,
}));

vi.mock("@tanstack/react-query", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@tanstack/react-query")>()),
  // THE SHEET'S READ is refused; the downloads read (`readDownloads`) says whether the client is off.
  useQuery: (options: { queryKey: readonly unknown[] }) => String(options.queryKey[0]).endsWith("/acquisition/downloads")
    ? { data: { clientAvailable: false, clientOff: held.clientOff }, error: null, isError: false }
    : { data: held.data, error: held.error, isError: held.error !== null },
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({ holds: () => held.sees }),
}));

// THE SENTENCE, WRITTEN OUT: reading it from the catalogue would make the test agree with the code.
const UNAVAILABLE = "qBittorrent ne répond pas."; // french-ok: the sentence the block must show
const OFF = "Le client de torrents est désactivé."; // french-ok: the sentence for a client switched off
const HEADING = "Cross-seed, tracker par tracker"; // french-ok: the block's rendered heading

const away = { status: 503, code: "download.client_unavailable", title: "The download client does not answer." };

/**
 * The block's markup, in French.
 *
 * @returns The markup.
 */
function sheet(): string {
  void i18next.changeLanguage("fr");
  return renderToStaticMarkup(createElement(MediaCrossSeed, { provider: "tmdb", identifier: "603" }))
    .replace(/&#x27;/g, "'");
}

describe("the sheet's cross-seed block over a client that does not answer", () => {
  it("says so under its heading", () => {
    Object.assign(held, { error: away, data: undefined, sees: true, clientOff: false });

    const html = sheet();

    expect(html).toContain('data-part="media/cross-seed"');
    expect(html).toContain(HEADING);
    expect(html).toContain('data-part="media/cross-seed-client-unavailable"');
    expect(html).toContain(UNAVAILABLE);
  });

  it("says nothing to an account that may not see the trackers", () => {
    Object.assign(held, { error: away, data: undefined, sees: false });

    expect(sheet()).toBe("");
  });

  it("draws no block for another failure", () => {
    Object.assign(held, { error: { status: 500, code: "internal" }, data: undefined, sees: true });

    expect(sheet()).toBe("");
  });

  it("keeps the rows already read when a later read is refused", () => {
    Object.assign(held, {
      error: away, sees: true,
      data: { torrents: [{ infoHash: "a".repeat(40), name: "Film", tracker: null, pairs: [], titleExcluded: false }] },
    });

    const html = sheet();

    expect(html).toContain('data-part="media/cross-seed-origin-name"');
    expect(html).not.toContain("media/cross-seed-client-unavailable");
  });

  it("says the client is switched off, not that it does not answer, when the configuration turned it off", () => {
    Object.assign(held, { error: away, data: undefined, sees: true, clientOff: true });

    const html = sheet();

    expect(html).toContain('data-part="media/cross-seed-client-unavailable"');
    expect(html).toContain(OFF);
    expect(html).not.toContain(UNAVAILABLE);
  });
});
