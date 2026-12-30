// The second pill of « Torrents »: what may go is told from what is still owed, with how many and how much.
import { beforeEach, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import i18next from "../../i18n";
import { producerFor, type PanelCache } from "../../ui/panel/contract";

const held = vi.hoisted(() => ({ state: {} as Record<string, unknown>, more: [] as unknown[] }));
const GIB = 1024 ** 3;
/** One folder on two trackers: over on one, owed on the other. */
const SHARED = [
  { name: "s", tracker: "v3x", deadlineState: "met", sizeBytes: 5 * GIB },
  { name: "s", tracker: "c411", deadlineState: "dated", sizeBytes: 5 * GIB },
];
const DOWNLOADS = [
  { name: "a", tracker: "c411", deadlineState: "met", sizeBytes: 2 * GIB },
  { name: "b", tracker: "tr4ker", deadlineState: "released", sizeBytes: 3 * GIB },
  { name: "c", tracker: "c411", deadlineState: "dated", sizeBytes: 4 * GIB },
];
vi.mock("../../lib/store-access", () => ({ useUiState: () => held.state, store: { read: () => ({ state: held.state }) } }));
vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()), useDownloads: () => ({ data: { downloads: [...DOWNLOADS, ...held.more] } }),
}));

import { TrackerSelector } from "./tracker-selector";
import "./panel-selector";

const TRACKERS = [{ name: "c411", disabled: null }, { name: "tr4ker", disabled: null }];
const cache = {
  held: (key: readonly unknown[]) => String(key[0]).endsWith("/trackers") ? TRACKERS : { downloads: [...DOWNLOADS, ...held.more] },
} as unknown as PanelCache;
/** What a panel's choices say, whitespace folded. */
const said = (id: string) => JSON.stringify(producerFor(id)?.("", cache)).replace(/\s/g, " ");

beforeEach(async () => { await i18next.changeLanguage("fr"); held.state = {}; held.more = []; });

it("draws the pill, names the choice in force and says how many both filters keep and what they weigh", () => {
  expect(renderToStaticMarkup(<TrackerSelector />)).toContain("Toutes les obligations"); // french-ok: the pill at rest
  held.state = { trackersFilter: "c411", trackersObligation: "done" };
  const words = renderToStaticMarkup(<TrackerSelector />).replace(/<[^>]*>/g, " ").replace(/\s+/g, " ").trim();
  // THE TRACKER'S PILL COUNTS WHAT THE LIST SHOWS: one of its two entries is over.
  expect(words).toBe("C411 1 Obligation terminée 1 · 2,0 Gio"); // french-ok: the two pills' words
});

it("says of each choice how many torrents it holds and what they weigh, on the tracker in force", () => {
  expect(said("obligation-selector")).toContain("2 torrents · 5,0 Gio"); // french-ok: the choice's hint
  held.state = { trackersFilter: "c411" };
  expect(said("obligation-selector")).toContain("1 torrent · 2,0 Gio"); // french-ok: the choice's hint
});

it("says of each tracker how many torrents the obligation in force keeps", () => {
  expect(said("trackers-selector")).toMatch(/3 torrents.*2 torrents.*1 torrent"/);
  held.state = { trackersObligation: "open" };
  expect(said("trackers-selector")).toMatch(/1 torrent".*1 torrent".*0 torrent"/);
});

it("says that a file still owed to another tracker frees nothing, and keeps its size out", () => {
  held.more = SHARED;
  expect(said("obligation-selector")).toContain("3 torrents · 5,0 Gio · 1 encore dû à un autre tracker"); // french-ok: the choice's hint
  held.state = { trackersFilter: "v3x", trackersObligation: "done" };
  // NOTHING TO WIN IS NO FIGURE: « 0 o » would read as an empty torrent.
  const words = renderToStaticMarkup(<TrackerSelector />).replace(/<[^>]*>/g, " ").replace(/\s+/g, " ").trim();
  expect(words).toBe("V3X 1 Obligation terminée 1"); // french-ok: the two pills' words
  expect(said("obligation-selector")).toContain("1 torrent · 1 encore dû à un autre tracker"); // french-ok: the choice's hint
});
