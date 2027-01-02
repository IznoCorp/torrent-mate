// What « Lecture » draws: the rows, the empty and away states, the history's rows and « Vu par », by the rights held.
import { createElement, type ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";

import i18next from "../../i18n";
import type { Schemas } from "../../lib/contract-schemas";
import { PlayingTab } from "./now-tab";
import { PlaybackDetail, ViewingDetail } from "./detail";
import { HistoryTab } from "./history-tab";
import { PlaybackPage } from "./page";
import { SeenBy } from "./seen-by";
import { ViewingRow } from "./rows";
import { latestQuery, playbacksQuery, viewersQuery, type Now } from "./queries";
import { remoteDevicesQuery } from "./remote-queries";

const ui = vi.hoisted(() => ({ rights: [] as string[], beside: false, chosen: "", tab: "now", query: "", remoteOn: false }));

vi.mock("../../lib/beside", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/beside")>()),
  useBeside: () => ui.beside,
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ playChosen: ui.chosen, playTab: ui.tab, playQuery: ui.query }), writeUiState: () => undefined,
}));

vi.mock("../../lib/account", () => ({
  useRights: () => ({ known: true, remoteOn: ui.remoteOn, holds: (right: string) => ui.rights.includes(right) }),
}));

const THEO = { id: 5, name: "Théo", circle: "home" as const, me: false };
const PLAYBACK: Schemas["Playback"] = {
  playId: "a", person: THEO, device: { id: 2, name: "Télé de la chambre", kind: "television" },
  played: { kind: "movie", title: "Minuit à Port-Clair", year: 2024, medium: { provider: "tmdb", providerId: "1" } },
  state: "paused", positionMs: 4_720_000, positionAt: 0, durationMs: 6_655_000, startedAt: 0, atHome: false,
  delivery: "converted", resolutionFrom: "4K", resolutionTo: "1080p", kbps: 7600, reason: "video_format",
  commandable: false, stoppable: false,
};
const GONE: Schemas["Viewing"] = {
  id: 1, person: { ...THEO, me: true }, finished: true, marked: false, endedAt: 1_000_000,
  played: { kind: "episode", showTitle: "Les Archives du nord", season: 2, episode: 7 },
};

/** A piece drawn over what the server answered. */
function drawn(node: ReactElement, answers: [readonly unknown[], unknown][] = []): string {
  const client = new QueryClient();
  for (const [key, data] of answers) client.setQueryData(key, data as never);
  return renderToStaticMarkup(createElement(QueryClientProvider, { client }, node));
}

const now = (answer: Partial<Now>) => drawn(createElement(PlayingTab), [
  [playbacksQuery.queryKey, { plex: "heard", playbacks: [], ...answer }],
  [latestQuery.queryKey, { total: 1, viewings: [GONE] }],
]);

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  ui.rights = ["playback.view", "library.read"];
  ui.remoteOn = false;
  ui.tab = "now";
  ui.query = "";
  ui.beside = false;
  ui.chosen = "";
});

describe("a playback", () => {
  it("says who, on what, where it stands and how it is sent, in plain words", () => {
    const html = now({ playbacks: [PLAYBACK] });
    for (const said of ["Minuit à Port-Clair", "2024 · Film", "Théo · Télé de la chambre<",
      "1:18:40 / 1:50:55", "En pause", "Converti", "7,6\u00a0Mb/s"]) expect(html).toContain(said);
    expect(html).not.toContain('data-part="playback/empty"');
  });

  it("offers no command of any kind, and gives the why in its detail", () => {
    const html = now({ playbacks: [PLAYBACK] }) + drawn(createElement(PlaybackDetail, { playback: PLAYBACK, now: 0 }));
    for (const word of ["Arrêter", "Lire sur", ' disabled=""', "réservé"]) expect(html).not.toContain(word);
    expect(html).toContain("L&#x27;appareil ne lit pas ce format d&#x27;image");
    expect(html).toContain("Converti, 4K vers 1080p");
    expect(html).toContain("Voir la fiche");
  });

  it("says an unknown device", () => {
    expect(now({ playbacks: [{ ...PLAYBACK, device: undefined, atHome: true }] })).toContain("Théo · Appareil inconnu");
  });

  it("says what plays on the server's own network, and nothing of what plays elsewhere", () => {
    expect(now({ playbacks: [{ ...PLAYBACK, atHome: true }] })).toContain("Télé de la chambre, en local"); // french-ok: the line, asserted
    for (const atHome of [false, null]) expect(now({ playbacks: [{ ...PLAYBACK, atHome }] })).toContain("Télé de la chambre<");
  });
});

describe("on a desktop", () => {
  const two = [PLAYBACK, { ...PLAYBACK, playId: "b", device: { id: 3, name: "Firefox", kind: "browser" as const } }];

  it("offers no sheet to an account that reads none", () => {
    ui.rights = ["playback.view"];
    const html = drawn(createElement(PlaybackDetail, { playback: PLAYBACK, now: 0 }));
    expect(html).toContain('data-part="playback/facts"');
    expect(html).not.toContain("data-playback-sheet");
  });

  it("stands the chosen playback's detail beside the list, its row marked", () => {
    ui.beside = true;
    ui.chosen = "b";
    const html = now({ playbacks: two });
    expect(html).toContain('data-part="split/detail"');
    expect(html).toContain('data-part="playback/on">Firefox<');
    expect(html.match(/aria-current="true"/g)).toHaveLength(1);
  });

  it("draws the list alone on a phone, whatever was chosen", () => {
    ui.chosen = "b";
    expect(now({ playbacks: two })).not.toContain('data-part="playback/detail"');
  });
});

describe("when nothing plays", () => {
  it("says so and recalls the latest viewings", () => {
    const html = now({});
    expect(html).toContain("Personne ne regarde rien en ce moment.");
    expect(html).toContain('data-part="playback/latest"');
  });

  it("recalls three rows, an evening of one show being one of them, whole", () => {
    const sitting = Array.from({ length: 19 }, (_, at) => ({
      ...GONE, id: 100 - at, startedAt: 2_000_000 - at * 1300, endedAt: 2_001_200 - at * 1300, played: { ...GONE.played, episode: 30 - at },
    }));
    const films = [1, 2, 3].map((id) => ({ ...GONE, id, endedAt: 1_000_000 - id * 90_000, played: { kind: "movie" as const, title: `Film ${id}` } }));
    const html = drawn(createElement(PlayingTab), [
      [playbacksQuery.queryKey, { plex: "heard", playbacks: [] }], [latestQuery.queryKey, { total: 22, viewings: [...sitting, ...films] }],
    ]);
    expect(html).toContain(i18next.t("screens.playback.run", { count: 19, from: "S02E12", to: "E30" }));
    expect(html.match(/data-viewing=/g)).toHaveLength(3);
  });

  it("counts an episode started twice once", () => {
    const twice = { marked: false, viewings: [2, 1].map((id) => ({ ...GONE, id })) };
    expect(drawn(createElement(ViewingRow, { row: twice }))).not.toContain(" à la suite"); // french-ok: the words asserted
  });

  it("never says nobody watches when Plex is not heard", () => {
    const html = now({ plex: "away", heardAt: 0 });
    expect(html).not.toContain("Personne ne regarde");
    expect(html).toContain("Plex ne répond plus depuis");
    expect(now({ plex: "away" })).toContain("Plex ne répond pas encore");
  });
});

describe("a viewing", () => {
  it("of a deleted title with no device says what is still known, and offers no sheet", () => {
    const html = drawn(createElement(ViewingDetail, { viewing: GONE }));
    expect(html).toContain("Les Archives du nord");
    expect(html).toContain("Épisode sans titre");
    expect(html).toContain("Appareil inconnu");
    expect(html).toContain("Ce titre n&#x27;est plus dans la médiathèque.");
    expect(html).toContain("Plex n&#x27;avait gardé que la date");
    expect(html).not.toContain("Voir la fiche");
  });

  it("marked in bulk is said as such, with no hours watched", () => {
    const row = { marked: true, viewings: [1, 2, 3].map((episode) => ({
      ...GONE, id: episode, marked: true, played: { ...GONE.played, episode },
    })) };
    const html = drawn(createElement(ViewingRow, { row }));
    expect(html).toContain("Marqués comme vus à la main");
    expect(html).toContain("3 épisodes, saison 2");
    expect(html.replace(/<[^>]*>/g, " ")).not.toContain("min");
  });
});

describe("« Vu par »", () => {
  const block = (people: Schemas["MediumPerson"][]) => drawn(
    createElement(SeenBy, { provider: "tvdb", id: "7", kind: "show", total: 18 }),
    [[viewersQuery("tvdb", "7", "show").queryKey, { people }]]);

  it("says who stands where", () => {
    const html = block([{ person: THEO, finished: true, episodes: 12, lastAt: 0, lastSeason: 2, lastEpisode: 5, playing: true }]);
    expect(html).toContain("S02E05, en ce moment");
    expect(html).toContain("12 sur 18");
  });

  it("says that nobody has watched it", () => {
    expect(block([])).toContain("Personne ne l&#x27;a encore regardé.");
  });

  it("is not there at all for an account without the right", () => {
    ui.rights = [];
    expect(block([])).toBe("");
  });
});

describe("the remote's right alone", () => {
  const page = () => drawn(createElement(PlaybackPage), [
    [remoteDevicesQuery.queryKey, { devices: [
      { device: { id: 2, name: "Télé de la chambre", kind: "television" }, state: "ready", seenAt: 0,
        playing: { kind: "movie", title: "Minuit à Port-Clair", year: 2024 } },
      { device: { id: 1, name: "Télé du salon", kind: "television" }, state: "ready", seenAt: 0 },
    ] }],
  ]);

  beforeEach(() => {
    ui.rights = ["playback.command"];
    ui.remoteOn = true;
    ui.tab = "history";
  });

  it("draws the devices and what is on them, and nobody", () => {
    const html = page();
    expect(html).toContain("Télé de la chambre");
    expect(html).toContain("Minuit à Port-Clair");
    expect(html).toContain("Prête, rien ne joue");
    for (const not of ['role="tab"', "Historique", "En cours", "Théo", 'data-part="playback/face"', "réservé"]) {
      expect(html).not.toContain(not);
    }
  });

  it("has no « Vu par »", () => {
    expect(drawn(createElement(SeenBy, { provider: "tvdb", id: "7", kind: "show" }))).toBe("");
  });

  it("has both tabs once the right to see is held", () => {
    ui.rights = ["playback.view", "playback.command"];
    expect(page()).toContain('role="tab"');
    expect(page()).toContain("Historique");
  });
});

describe("« Vu par » with no total from the sheet", () => {
  it("takes the read's own, so « n sur N » has its N", () => {
    ui.rights = ["playback.view"];
    const html = drawn(createElement(SeenBy, { provider: "tvdb", id: "7", kind: "show" }), [
      [viewersQuery("tvdb", "7", "show").queryKey, { episodes: 27, people: [
        { person: { id: 1, name: "Nadia", circle: "home", me: false }, finished: true, episodes: 8, lastAt: 0, playing: false },
      ] }],
    ]);
    expect(html).toContain("8 sur 27");
  });
});

describe("the history's search and filters", () => {
  const drawnTab = () => drawn(createElement(HistoryTab));

  it("stand where every other list's do: as wide as the page, not set in twice", () => {
    expect(drawnTab()).toMatch(/class="[^"]*-mx-7[^"]*" data-part="playback\/filters"/);
  });

  it("offer the cross that empties the search, as every other list does", () => {
    expect(drawnTab()).not.toContain("data-clear-filter");
    ui.query = "phare"; // french-ok: a word typed by a reader
    expect(drawnTab()).toContain('data-clear-filter="playQuery"');
  });
});
