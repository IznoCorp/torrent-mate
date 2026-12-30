// The second pill of « Torrents »: what may go is told from what is still owed, with how many and how much.
import { beforeEach, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import i18next from "../../i18n";
import { producerFor, type PanelCache } from "../../ui/panel/contract";

const held = vi.hoisted(() => ({ state: {} as Record<string, unknown> }));
const GIB = 1024 ** 3;
const DOWNLOADS = [
  { name: "a", tracker: "c411", deadlineState: "met", sizeBytes: 2 * GIB },
  { name: "b", tracker: "tr4ker", deadlineState: "released", sizeBytes: 3 * GIB },
  { name: "c", tracker: "c411", deadlineState: "dated", sizeBytes: 4 * GIB },
];
vi.mock("../../lib/store-access", () => ({ useUiState: () => held.state, store: { read: () => ({ state: held.state }) } }));
vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()), useDownloads: () => ({ data: { downloads: DOWNLOADS } }),
}));

import { TrackerSelector } from "./tracker-selector";
import "./panel-selector";

const cache = { held: () => ({ downloads: DOWNLOADS }) } as unknown as PanelCache;
/** What a panel's choices say, whitespace folded. */
const said = (id: string) => JSON.stringify(producerFor(id)?.("", cache)).replace(/\s/g, " ");

beforeEach(async () => { await i18next.changeLanguage("fr"); held.state = {}; });

it("draws the pill, names the choice in force and says how many both filters keep and what they weigh", () => {
  expect(renderToStaticMarkup(<TrackerSelector />)).toContain("Toutes les obligations"); // french-ok: the pill at rest
  held.state = { trackersFilter: "c411", trackersObligation: "done" };
  const words = renderToStaticMarkup(<TrackerSelector />).replace(/<[^>]*>/g, " ").replace(/\s+/g, " ").trim();
  // THE TRACKER'S PILL KEEPS ITS OWN COUNT: its two entries, one of them over.
  expect(words).toBe("C411 2 Obligation terminée 1 · 2,0 Gio"); // french-ok: the two pills' words
});

it("says of each choice how many torrents it holds and what they weigh, on the tracker in force", () => {
  expect(said("obligation-selector")).toContain("2 torrents · 5,0 Gio"); // french-ok: the choice's hint
  held.state = { trackersFilter: "c411" };
  expect(said("obligation-selector")).toContain("1 torrent · 2,0 Gio"); // french-ok: the choice's hint
});
