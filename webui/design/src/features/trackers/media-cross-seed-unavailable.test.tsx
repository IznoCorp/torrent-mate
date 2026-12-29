// The media sheet's cross-seed block over a download client that does not answer:
// `readMediaCrossSeed` is refused 503 `download.client_unavailable`, and the block
// says so — never nothing, which reads as a medium no torrent carries (NE-DOIT-PAS-5).
// A client the configuration switched OFF is no refusal: the read answers 200 with `clientOff`.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { MediaCrossSeed } from "./media-cross-seed";

const held = vi.hoisted(() => ({
  error: null as unknown, data: undefined as unknown, sees: true,
}));

vi.mock("@tanstack/react-query", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@tanstack/react-query")>()),
  // THE SHEET'S READ alone: nothing else is asked to tell an outage from a client switched off.
  useQuery: () => ({ data: held.data, error: held.error, isError: held.error !== null }),
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({ holds: () => held.sees }),
}));

// THE SENTENCE, WRITTEN OUT: reading it from the catalogue would make the test agree with the code.
const UNAVAILABLE = "qBittorrent ne répond pas."; // french-ok: the sentence the block must show
const OFF = "Le client de torrents est désactivé ou n'est pas configuré."; // french-ok: the sentence for a client off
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
    Object.assign(held, { error: away, data: undefined, sees: true });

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

  // NOTHING DRAWN READ AS A MEDIUM NO TORRENT CARRIES, whatever the read had failed on.
  it("says another failure too, with the way to read it again", () => {
    Object.assign(held, { error: { status: 500, title: "x", detail: "x", code: "internal", params: {} }, data: undefined, sees: true });

    const html = sheet();

    expect(html).toContain(HEADING);
    expect(html).toContain('data-part="surface-error/retry"');
    expect(html).not.toContain(UNAVAILABLE);
  });

  it("draws no block while the read is out", () => {
    Object.assign(held, { error: null, data: undefined, sees: true });

    expect(sheet()).toBe("");
  });

  it("keeps the rows already read when a later read is refused", () => {
    Object.assign(held, {
      error: away, sees: true,
      data: {
        torrents: [{ infoHash: "a".repeat(40), name: "Film", tracker: null, pairs: [], titleExcluded: false }],
        clientOff: false,
      },
    });

    const html = sheet();

    expect(html).toContain('data-part="media/cross-seed-origin-name"');
    expect(html).not.toContain("media/cross-seed-client-unavailable");
  });

  it("says the client is switched off, never that it does not answer, when the read answers clientOff", () => {
    Object.assign(held, { error: null, data: { torrents: [], clientOff: true }, sees: true });

    const html = sheet();

    expect(html).toContain('data-part="media/cross-seed-client-unavailable"');
    expect(html).toContain('data-client="off"');
    expect(html).toContain(OFF);
    expect(html).not.toContain(UNAVAILABLE);
  });

  it("says nothing of the client for a medium with no torrent while the client is on", () => {
    Object.assign(held, { error: null, data: { torrents: [], clientOff: false }, sees: true });

    expect(sheet()).toBe("");
  });

  it("draws a refusal as an outage again, whatever else the app knows of the client", () => {
    Object.assign(held, { error: away, data: undefined, sees: true });

    const html = sheet();

    expect(html).toContain('data-client="outage"');
    expect(html).not.toContain(OFF);
  });
});
