// What the remote's surfaces draw: nothing while it is off or without the right, only what a television announces,
// nobody's name, and the same places whatever television is chosen.
import { createElement, type ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import i18next from "../../i18n";
import type { Remote, Schemas } from "../../lib/contract-schemas";
import { mediaSheetQuery } from "../../lib/media-sheet";
import { connectionNotice } from "../../ui/variants";
import { rendererFor } from "../../ui/panel/contract";
import { PlaybackPage } from "./page";
import "./remote-panels";
import { PlayingTab } from "./now-tab";
import { latestQuery, playbacksQuery } from "./queries";
import { remoteDevicesQuery, remoteQuery, resumeQuery, type Devices } from "./remote-queries";
import { chooseSeason, resetRemoteSession } from "./remote-session";
import { EpisodeOpening, PlayOnTelevision } from "./remote-start-button";
import { still } from "./remote-variants";
import { RemoteStrip, STRIP_HEIGHT } from "./remote-strip";
import { RemoteView } from "./remote-view";

const ui = vi.hoisted(() => ({ remoteOn: true, rights: [] as string[], beside: false }));

vi.mock("../../lib/beside", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/beside")>()),
  useBeside: () => ui.beside,
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ playChosen: undefined, playTab: "now" }), writeUiState: () => undefined,
}));
vi.mock("../../lib/account", () => ({
  useRights: () => ({
    known: true, remoteOn: ui.remoteOn, holds: (right: string) => ui.rights.includes(right),
    holdsAny: (rights: string[]) => rights.some((right) => ui.rights.includes(right)),
  }),
}));

const EPISODE: Schemas["MediumPlayed"] = {
  kind: "episode", showTitle: "Les Veilleurs de brume", season: 2, episode: 5, title: "La Maison sur pilotis",
  medium: { provider: "tvdb", providerId: "990101" },
};
const LIVING: Schemas["RemoteDevice"] = {
  device: { id: 1, name: "Télé du salon", kind: "television" }, state: "ready", seenAt: 0, playing: EPISODE,
};
const ALL: Schemas["RemoteVerb"][] = ["play", "pause", "stop", "seek", "next", "previous", "jump", "audio", "subtitles", "volume"];
const remote = (patch: Partial<Remote> = {}): Remote => ({
  device: LIVING.device, state: "ready", controls: ALL, chapters: [], markers: [],
  audio: [{ id: 1, label: "Français", selected: true }], subtitles: [{ id: 1, label: "Anglais", selected: false }], volume: 40,
  now: { item: "q1", state: "playing", positionMs: 1_274_000, durationMs: 3_000_000 }, played: EPISODE,
  ...patch,
});
const OFF: Devices = { devices: [], everReady: false };
const ON: Devices = { devices: [LIVING], everReady: true };
const PLAYBACK: Schemas["Playback"] = {
  playId: "a", person: { id: 5, name: "Théo", circle: "home", me: false }, device: LIVING.device, played: EPISODE,
  state: "playing", positionMs: 0, positionAt: 0, startedAt: 0, atHome: true, delivery: "direct", commandable: false,
  stoppable: false,
};

function drawn(node: ReactElement, answers: [readonly unknown[], unknown][] = []): string {
  const client = new QueryClient();
  for (const [key, data] of answers) client.setQueryData(key, data as never);
  return renderToStaticMarkup(createElement(QueryClientProvider, { client }, node));
}

const read = (devices: Devices, one: Remote = remote()): [readonly unknown[], unknown][] => [
  [remoteDevicesQuery.queryKey, devices],
  [remoteQuery(1).queryKey, one],
  [playbacksQuery.queryKey, { plex: "heard", playbacks: [PLAYBACK] }],
  [latestQuery.queryKey, { total: 0, viewings: [] }],
];

const SHEET = createElement(PlayOnTelevision, { provider: "tvdb", providerId: "990101", kind: "show", title: "Les Veilleurs de brume" });

beforeEach(async () => {
  // A VIEWING'S PLACE MOVES WITH THE CLOCK: two draws either side of a second differed, once in a while.
  vi.useFakeTimers({ toFake: ["Date"], now: 1_800_000_000_000 });
  ui.remoteOn = true;
  await i18next.changeLanguage("fr");
  resetRemoteSession();
  ui.rights = ["playback.view", "playback.command"];
  ui.beside = false;
});

afterEach(() => { vi.useRealTimers(); });

describe("while the remote is off", () => {
  it("draws nothing of it: no card, no strip, no start button, and « Lecture » is the page without it", () => {
    ui.remoteOn = false;
    ui.rights = ["playback.view"];
    const without = drawn(createElement(PlayingTab), read(OFF));
    ui.rights = ["playback.view", "playback.command"];
    expect(drawn(createElement(PlayingTab), read(OFF))).toBe(without);
    expect(drawn(createElement(RemoteStrip), read(OFF))).toBe("");
    expect(drawn(SHEET, read(OFF))).toBe("");
    ui.beside = true;
    expect(drawn(createElement(PlayingTab), read(OFF))).not.toContain('data-part="remote');
  });

  it("draws nothing either for an account without the right, whatever the server lists", () => {
    ui.rights = ["playback.view"];
    for (const node of [createElement(PlayingTab), createElement(RemoteStrip), SHEET]) {
      const html = drawn(node, read(ON));
      expect(html).not.toContain('data-part="remote');
      expect(html).not.toContain("réservé");
    }
  });
});

describe("while a television is ready", () => {
  it("draws its card, its strip and its start button", () => {
    expect(drawn(createElement(PlayingTab), read(ON))).toContain('data-part="remote/card"');
    expect(drawn(createElement(RemoteStrip), read(ON))).toContain('data-part="remote/strip"');
    const sheet = drawn(SHEET, read(ON));
    expect(sheet).toContain('data-part="remote/start"');
    expect(sheet).toContain("Télé du salon");
  });

  it("offers a show after what plays only once its next episode is known", () => {
    const resume = (season?: number, episode?: number): [readonly unknown[], unknown] => [
      resumeQuery(1, { provider: "tvdb", providerId: "990101" }, "show").queryKey, { season, episode },
    ];
    const playing = read(ON, remote({ queue: { version: 1, items: [], shuffled: false, mayShuffle: true, stopAfter: false, editable: true } }));
    expect(drawn(SHEET, playing)).not.toContain('data-part="remote/add-next"');
    expect(drawn(SHEET, [...playing, resume()])).not.toContain('data-part="remote/add-next"');
    expect(drawn(SHEET, [...playing, resume(2, 6)])).toContain('data-part="remote/add-next"');
  });

  it.each([["playing", "En lecture"], ["paused", "En pause"]] as const)("wears « %s » on the card of the television", (playingState, said) => {
    const devices: Devices = { devices: [{ ...LIVING, playingState }], everReady: true };
    expect(drawn(createElement(PlayingTab), read(devices))).toContain(said);
    // A television that plays nothing wears neither.
    const idle = drawn(createElement(PlaybackPage), read({ devices: [{ ...LIVING, playing: undefined }], everReady: true }));
    for (const word of ["En lecture", "En pause"]) expect(idle).not.toContain(`>${word}<`);
  });

  it("names nobody on the remote, on the cards alone or for an account that only commands", () => {
    ui.rights = ["playback.command"];
    const page = drawn(createElement(PlaybackPage), read(ON));
    expect(page).toContain('data-part="remote/card"');
    for (const absent of ["Théo", "Historique", 'data-part="playback/list"']) expect(page).not.toContain(absent);
    expect(drawn(createElement(RemoteView, { device: LIVING, layout: "screen" }), read(ON))).not.toContain("Théo");
  });

  // « pourquoi je vois Apple TV dans la liste alors que l'app ne la voit pas », the operator, 2027-01-02: what Plex does
  // not announce is nowhere, and no word tells why.
  it("says that no player was found and where they are looked for, and names none", () => {
    const none: Devices = { devices: [], everReady: false };
    ui.rights = ["playback.command"];
    expect(drawn(SHEET, read(none))).toBe("");
    const page = drawn(createElement(PlaybackPage), read(none));
    for (const part of ["remote/none", "remote/network"]) expect(page).toContain(`data-part="${part}"`);
    expect(page).not.toContain('data-part="remote/card"');
  });

  it("says under the remote itself where the players are looked for", () => {
    expect(drawn(createElement(RemoteView, { device: LIVING, layout: "screen" }), read(ON))).toContain('data-part="remote/network"');
  });
});

describe("an episode on its show's sheet", () => {
  const opening = createElement(EpisodeOpening, {
    provider: "tvdb", providerId: "990101", title: "Les Veilleurs de brume", season: 2, episode: 6,
  });

  it("opens its panel for who may command, once a television was ready, and bears no act of its own", () => {
    const html = drawn(opening, read(ON));
    expect(html).toContain('data-part="remote/episode-open"');
    expect(html).toContain("S02E06");
    expect(html).not.toContain("<svg");
  });

  it("opens it while that television is off, and nothing before any was ready or without the right", () => {
    const off: Devices = { devices: [{ ...LIVING, state: "seen", playing: undefined }], everReady: true };
    expect(drawn(opening, read(off))).toContain('data-part="remote/episode-open"');
    expect(drawn(opening, read(OFF))).toBe("");
    ui.rights = ["playback.view"];
    expect(drawn(opening, read(ON))).toBe("");
  });
});

describe("the seasons of the show that plays", () => {
  const SHEET_KEY = mediaSheetQuery("tvdb", "990101", "show").queryKey;
  const episodes = { 1: [{ number: 1, title: "Un" }], 2: [{ number: 5, title: "Deux" }], 3: [{ number: 1, title: "Trois" }] };
  const list = () => drawn(createElement(RemoteView, { device: LIVING, layout: "screen" }), [...read(ON), [SHEET_KEY, { episodes }]]);

  beforeEach(() => { ui.rights = ["playback.command", "library.read"]; });

  it("are chosen by the one pill every list has, which says the season shown", () => {
    const html = list();
    expect(html.match(/data-part="pill\/select"/g)).toHaveLength(1);
    expect(html).toContain("Saison 2");
    for (const other of ["Saison 1", "Saison 3"]) expect(html).not.toContain(other);
    expect(html).toContain("Deux");
  });

  it("show another one once it is chosen, for that show alone", () => {
    chooseSeason("tvdb:990101", 3);
    expect(list()).toContain("Trois");
    chooseSeason("tvdb:1", 3);
    expect(list()).toContain("Deux");
  });
});

describe("the head of the remote", () => {
  const head = () => drawn(createElement(RemoteView, { device: LIVING, layout: "screen" }), read(ON))
    .match(/<button[^>]*data-part="remote\/head"[^>]*>/)![0];

  it("leads to the sheet of what plays for an account that reads sheets, and nowhere for another", () => {
    ui.rights = ["playback.command", "library.read"];
    expect(head()).toContain("data-playback-sheet=");
    ui.rights = ["playback.command"];
    expect(head()).not.toMatch(/data-playback-sheet=|aria-label=/);
  });
});

describe("the sheet offered by the remote", () => {
  const QUEUE: Remote["queue"] = {
    editable: false, stopAfter: false, items: [{ item: "q1", played: EPISODE }, { item: "q2", played: { ...EPISODE, episode: 6 } }],
  } as Remote["queue"];
  const block = (view: string, argument = "") => drawn(
    rendererFor("remote")!({ type: "remote", view, deviceId: 1, argument } as never) as ReactElement,
    [...read(ON, remote({ queue: QUEUE })),
      [mediaSheetQuery("tvdb", "990101", "show").queryKey, { episodes: { 2: [{ number: 6, title: "Deux" }] } }]]);

  it.each([["more", ""], ["queue", "q2"], ["episode", "2.6"]])("stands in the panel « %s » for an account that reads sheets alone", (view, argument) => {
    ui.rights = ["playback.command", "library.read"];
    expect(block(view, argument)).toContain('data-part="remote/see"');
    ui.rights = ["playback.command"];
    expect(block(view, argument)).not.toContain('data-part="remote/see"');
  });

  it("stands under the recent titles for an account that reads sheets alone", () => {
    const recent = [{ provider: "tvdb", id: "990101", kind: "show", title: "Les Veilleurs de brume" }];
    vi.stubGlobal("localStorage", { getItem: (key: string) => key === "tm.remote.recent" ? JSON.stringify(recent) : null });
    resetRemoteSession();
    const idle = () => drawn(createElement(RemoteView, { device: { ...LIVING, playing: undefined }, layout: "screen" }),
      read(ON, remote({ now: undefined, played: undefined })));
    ui.rights = ["playback.command", "library.read"];
    expect(idle()).toContain('data-playback-sheet="show:tvdb:990101"');
    ui.rights = ["playback.command"];
    expect(idle()).toContain('data-part="remote/recent"');
    expect(idle()).not.toContain("data-playback-sheet");
    vi.unstubAllGlobals();
  });
});

describe("the strip at the foot of a page", () => {
  it("bears what else stands there: the notice of a lost connection starts at its top", () => {
    const html = drawn(createElement(RemoteStrip), read(ON));
    expect(html).toContain(`h-[${STRIP_HEIGHT.replaceAll(" ", "")}]`);
    expect(connectionNotice()).toContain("+var(--tm-strip-h,0px)+");
  });
});

describe("a picture of the remote", () => {
  it("is never see-through, whatever its state", () => {
    for (const size of ["big", "bigFilm", "film", "row", "head"] as const) expect(still({ size })).not.toContain("opacity");
  });
});

describe("what a television takes", () => {
  const view = (one: Remote) => drawn(createElement(RemoteView, { device: LIVING, layout: "screen" }), read(ON, one));
  const parts = (html: string) => [...html.matchAll(/data-part="(remote\/[a-z-]+)"/g)].map((match) => match[1]);

  it("is all it draws: one ability missing removes its button and nothing else", () => {
    const whole = parts(view(remote()));
    for (const part of ["remote/previous", "remote/back", "remote/toggle", "remote/forward", "remote/next", "remote/audio",
      "remote/subtitles", "remote/volume"]) expect(whole).toContain(part);
    const silent = parts(view(remote({ controls: ALL.filter((verb) => verb !== "volume") })));
    expect(silent).toEqual(whole.filter((part) => part !== "remote/volume"));
  });

  it("keeps five places in the line of buttons, however few it takes", () => {
    const few = view(remote({ controls: ["play", "pause"] }));
    const line = few.slice(few.indexOf('data-part="remote/transport"'), few.indexOf('data-part="remote/tracks"'));
    expect(line.match(/w-\[(48|52|76)px\]/g)).toHaveLength(5);
  });

  it("disables everything while the television is silent, and offers another", () => {
    const html = view(remote({ state: "silent", now: undefined, controls: [] }));
    expect(html).toContain('data-part="remote/silent"');
    expect(html).not.toContain('data-part="remote/transport"');
  });
});
