// The quality screen draws what the server holds — a follow's floor, the default profile's audio — and nothing else.
//
// WHAT THIS HOLDS. The screen drew a floor, three audio tracks and two locks over the browser's own state, and its
// « Enregistrer » carried a sentence (« Profil enregistré ») and no act (BUGS.md, settings, old rows 651 and 859). A
// follow's screen now holds its floor alone, the default profile its accepted audio alone, each read from the
// server's answer; a medium nothing can be sent for has no control. The sentences are written out here, not read back
// from the catalogue.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";

const route = vi.hoisted(() => ({ name: "global", search: {} as { title?: string; kind?: string } }));
// What the releases read answers: the candidates on record for the title, or nothing while it is out.
const releases = vi.hoisted(() => ({ data: [] as unknown[] | undefined }));
// What the follows' read and the catalogue answer, and what the account may do.
const held = vi.hoisted(() => ({
  follow: undefined as Record<string, unknown> | undefined,
  ambiguous: false,
  // Whether what stands at the address is a season asked once.
  request: false,
  // Why the follows were not read, when their read is refused.
  failure: undefined as unknown,
  audio: { identifier: "acquire:acquire.accepted_audio", value: ["VF"] } as {
    identifier: string;
    value: string[];
  } | null,
  rights: true,
  // Whether the account asked for the follow; one that did not still settles it when it pilots every acquisition.
  requester: true,
  own: true,
  pending: undefined as { value: unknown } | undefined,
  waiting: 0,
  // What a save made without network still carries for the follow.
  unsent: undefined as object | undefined,
}));
vi.mock("@tanstack/react-router", () => ({
  useParams: () => ({ name: route.name }),
  useSearch: () => route.search,
}));
vi.mock("@tanstack/react-query", () => ({ useQueryClient: () => ({}) }));
vi.mock("./queries", () => ({ useReleases: () => ({ data: releases.data }) }));
vi.mock("./taken-below-read", () => ({ useTakenBelow: () => () => false }));
vi.mock("../acquisition/queries", async (original) => ({
  ...(await original<typeof import("../acquisition/queries")>()),
  useGrabNextSearch: () => ({ data: undefined }),
}));
vi.mock("../../lib/engine-drawing", () => ({
  useEngineDrawing: () => ({ icons: {} }),
}));
vi.mock("../../ui/icon", () => ({ Icon: () => null }));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ scen: "" }),
  useStoreContent: () => 0,
  writeUiState: vi.fn(),
}));
vi.mock("../../lib/shell-doors", () => ({
  bridge: { back: vi.fn() },
  toast: { show: vi.fn() },
}));
vi.mock("../../lib/own-quality", () => ({
  FOLLOW_KEY_ADDRESS: /^[a-z]+:[^:\s]+$/,
  useJoinedProfile: () => ({ data: held.requester ? { joins: false } : { joins: true, subtitlesAccepted: false, override: { sources: ["BluRay"] } } }),
  useFollowOf: () => held.follow,
  useFollowAt: () => ({
    follow: held.follow,
    ambiguous: held.ambiguous,
    request: held.request,
    read: held.failure === undefined,
    ...(held.failure === undefined ? {} : { failure: held.failure }),
  }),
  useAcceptedAudio: () => held.audio,
  useHeldProfile: () => [held.unsent, async () => undefined],
  saveProfile: vi.fn(),
  saveAcceptedAudio: vi.fn(),
}));
vi.mock("../../lib/pending-edits-door", () => ({
  pendingEdits: () => ({
    pending: () => held.pending,
    waiting: () => held.waiting,
    file: vi.fn(),
    save: vi.fn(),
    refusal: () => undefined,
  }),
}));
vi.mock("../../lib/account", () => ({
  useRights: () => ({ forbidden: [], holds: () => held.rights }),
}));
// The save the screen hands to its button and to the question asked at the leave: the button's own press.
const saves: (() => Promise<boolean>)[] = [];
vi.mock("../../lib/screen-draft", async (original) => ({
  ...(await original<typeof import("../../lib/screen-draft")>()),
  useDraftSaid: (_address: string, screen: { save: () => Promise<boolean> }) => {
    saves.push(screen.save);
    return screen.save;
  },
}));
vi.mock("../../lib/rights", () => ({ isOwn: () => held.own, isRequester: () => held.requester }));
vi.mock("../../lib/query-client", () => ({ sharedQueryClient: undefined }));

/** The screen as the reader sees it: its bar note, its text, and its markup. */
async function readQualityScreen(): Promise<{
  note: string;
  text: string;
  html: string;
}> {
  await i18next.changeLanguage("fr");
  const { QualityScreen } = await import("./quality-screen");
  const html = renderToStaticMarkup(createElement(QualityScreen));
  const note =
    html.match(
      /<span class="[^"]*">([^<]*)<\/span><\/div><div[^>]*data-part="viewport"/,
    )?.[1] ?? "";
  return {
    note,
    text: html
      .replace(/<[^>]*>/g, "")
      .replace(/&#x27;/g, "'")
      .replace(/[ \n]+/g, " "),
    html,
  };
}

/** The options drawn checked, by the attribute that names each. */
const checked = (html: string, attribute: string) =>
  [
    ...html.matchAll(
      new RegExp(
        `<button[^>]*aria-checked="true"[^>]*${attribute}="([^"]*)"`,
        "g",
      ),
    ),
  ].map((match) => match[1]);

const DUNE = {
  title: "Dune",
  kind: "movie",
  ids: { tmdb: 438631 },
  ownQuality: "1080p",
  quality: "2160p",
};

beforeEach(() => {
  route.search = {};
  held.follow = undefined;
  held.ambiguous = false;
  held.request = false;
  held.audio = { identifier: "acquire:acquire.accepted_audio", value: ["VF"] };
  held.rights = true;
  held.requester = true;
  held.own = true;
  held.pending = undefined;
  held.waiting = 0;
  held.unsent = undefined;
  releases.data = [];
});

describe("a follow's choice not saved yet", () => {
  it("is found again by the screen drawn anew", async () => {
    const { keepDraft } = await import("../../lib/screen-draft");
    held.follow = DUNE;
    route.name = "tmdb:438631";
    expect(checked((await readQualityScreen()).html, "data-qres")).toEqual(["1080p"]);

    keepDraft("/quality/tmdb:438631", { floor: "720p", exception: true });
    const { html } = await readQualityScreen();
    keepDraft("/quality/tmdb:438631", {});

    expect(checked(html, "data-qres")).toEqual(["720p"]);
    expect(html).toMatch(/aria-checked="true"[^>]*data-qexception/);
    expect(html).not.toMatch(/data-save-profile=""[^>]*disabled/);
  });

  it("says before the save that it searches again what the profile refused, and downloads it", async () => {
    const { keepDraft } = await import("../../lib/screen-draft");
    const said = (count: number) => i18next.t("screens.profile.startsSearch", { count });
    route.name = "tmdb:438631";
    held.follow = { ...DUNE, ownQuality: "1080p", quality: "1080p", refusedByProfile: 2 };
    expect((await readQualityScreen()).html).not.toContain('data-part="profile/searches"');

    for (const draft of [{ floor: null }, { exception: true }, { override: { sources: ["BluRay" as const] } }]) {
      keepDraft("/quality/tmdb:438631", draft);
      const { text, html } = await readQualityScreen();
      expect(text).toContain(said(2));
      expect(html.indexOf('data-part="profile/searches"')).toBeLessThan(html.indexOf("data-save-profile"));
    }
    expect(said(2)).toContain("téléchargées si une version convient"); // french-ok: the download is said

    // NONE REFUSED, OR A FLOOR ANOTHER REQUESTER'S HIGHER ONE COVERS: nothing is searched, nothing is promised.
    held.follow = { ...DUNE, ownQuality: "1080p", quality: "1080p" };
    expect((await readQualityScreen()).html).not.toContain('data-part="profile/searches"');
    held.follow = { ...DUNE, refusedByProfile: 2 };
    keepDraft("/quality/tmdb:438631", { floor: "720p" });
    expect((await readQualityScreen()).html).not.toContain('data-part="profile/searches"');
    keepDraft("/quality/tmdb:438631", {});
  });

  it("says once saved what was written, and the search only where one started", async () => {
    await i18next.changeLanguage("fr");
    const { profileSaved } = await import("./quality-screen");
    const everything = { floor: "1080p", subtitlesAccepted: true, override: { codecs: ["x264" as const] } };
    const now = { quality: "2160p" as const, subtitlesAccepted: true, profileOverride: { codecs: ["x264" as const] } };

    const said = profileSaved(everything, { refusedByProfile: 1 }, now, i18next.t);
    for (const one of ["2160p", "VOSTFR", "x264 seulement", i18next.t("screens.profile.searchedAgain")]) // french-ok: screens.profile.only
      expect(said).toContain(one);
    expect(profileSaved({ override: {} }, {}, {}, i18next.t))
      .toBe(`${i18next.t("screens.profile.saved")} ${i18next.t("screens.profile.savedNoOverride")}`);
  });

  it("says when the next search comes, where the save started none", async () => {
    await i18next.changeLanguage("fr");
    const { profileSaved } = await import("./quality-screen");
    const fire = new Date(2030, 0, 1, 3, 40).toISOString();
    const wanting = { status: "pending" as const, refusedByProfile: 0 };
    const next = i18next.t("screens.acquisition.nextSearch", { at: "3 h 40" });

    expect(profileSaved({ floor: "2160p" }, wanting, wanting, i18next.t, false, fire)).toContain(next);
    // ONE STARTED, OR NOTHING IS SOUGHT: no hour is promised.
    expect(profileSaved({ floor: "2160p" }, { ...wanting, refusedByProfile: 1 }, wanting, i18next.t, false, fire))
      .not.toContain(next);
    const done = { status: "up_to_date" as const };
    expect(profileSaved({ floor: "2160p" }, done, done, i18next.t, false, fire)).not.toContain(next);
  });
});

describe("a title being replaced", () => {
  it("says that only a better version is taken, whatever is chosen here", async () => {
    const said = (i18next.t("screens.profile.replacing") as string).replace(/[ \n]+/g, " ");
    route.name = "tmdb:438631";
    held.follow = DUNE;
    expect((await readQualityScreen()).text).not.toContain(said);

    held.follow = { ...DUNE, replacing: true, profileOverride: { prefers: { resolution: "720p" } } };
    expect((await readQualityScreen()).text).toContain(said);
    expect(said).toContain("seule une version meilleure que la vôtre sera prise"); // french-ok: his words for it
    // A HIGHER FLOOR IS HOW ANOTHER QUALITY IS ASKED: the page never says the profile can only set releases aside.
    expect(said).toContain("résolution minimale plus haute que la vôtre"); // french-ok: the way to another quality
    expect(said).not.toContain("jamais en faire accepter"); // french-ok: the sentence that was false
    // A COPY WHOSE QUALITY WAS NEVER READ IS COMPARED WITH NOTHING: said as the confirmation says it.
    for (const language of ["fr", "en"]) {
      const words = i18next.getFixedT(language);
      const lower = language === "fr" ? "peut être de qualité inférieure ou identique" : "may be of lower or identical quality"; // french-ok: verbs.replacement.uncompared.text
      expect(words("verbs.replacement.uncompared.text")).toContain(lower);
      expect(words("screens.profile.replacing")).toContain(lower);
    }
  });
});

describe("a profile its requesters share", () => {
  it("says that it holds for everyone who asked for the title", async () => {
    route.name = "tmdb:438631";
    held.follow = DUNE;
    expect((await readQualityScreen()).text).toContain("Ce réglage vaut pour tous ceux qui ont demandé ce titre"); // french-ok: his words
  });

  it("names the floor in force, not the account's own lower one", async () => {
    route.name = "tmdb:438631";
    held.follow = DUNE; // its own 1080p, under another requester's 2160p
    expect((await readQualityScreen()).html).toMatch(/data-part="profile\/changes">2160p/);
  });
});

describe("a save the network has not taken yet", () => {
  it("is drawn, said, and what the next change is written over", async () => {
    const { keepDraft } = await import("../../lib/screen-draft");
    const { saveProfile } = await import("../../lib/own-quality");
    vi.mocked(saveProfile).mockReset().mockResolvedValue({ kind: "held" });
    route.name = "tmdb:438631";
    held.follow = DUNE;
    held.unsent = { override: { sources: ["BluRay"] }, subtitlesAccepted: true };
    const { html, text } = await readQualityScreen();
    expect(checked(html, "data-qkeep")).toEqual(["sources:BluRay"]);
    expect(text).toContain((i18next.t("screens.profile.held") as string).replace(/[ \n]+/g, " "));
    expect(html).toMatch(/<button[^>]*data-save-profile=""[^>]*disabled=""/);

    // TAKEN BACK, it is a change too: the write that waits carries it.
    keepDraft("/quality/tmdb:438631", { exception: false, override: { sources: ["BluRay"], codecs: ["x264"] } });
    await readQualityScreen();
    expect(await saves.at(-1)!()).toBe(true);
    expect(vi.mocked(saveProfile).mock.calls[0][2])
      .toEqual({ subtitlesAccepted: false, override: { sources: ["BluRay"], codecs: ["x264"] } });
  });
});

describe("« Enregistrer »", () => {
  it.each([
    ["each part changed, in one write", { floor: "720p", exception: true, override: { codecs: ["x264"] } }, true,
      { floor: "720p", subtitlesAccepted: true, override: { codecs: ["x264"] } }],
    ["a floor taken off as null, and no part left as it was", { floor: null, exception: false, override: {} }, true, { floor: null }],
    ["an override emptied as an empty one", { override: {} }, true, { override: {} }],
    ["never the floor of an account that did not ask for the title", { floor: "720p", exception: true }, false,
      { subtitlesAccepted: true }],
  ] as [string, object, boolean, Record<string, object | string | boolean | null>][])("sends %s", async (_named, draft, requester, parts) => {
    const { keepDraft } = await import("../../lib/screen-draft");
    const { saveProfile } = await import("../../lib/own-quality");
    vi.mocked(saveProfile).mockReset().mockResolvedValue({ kind: "held" });
    route.name = "tmdb:438631";
    held.requester = requester;
    held.follow = { ...DUNE, ...(JSON.stringify(parts.override) === "{}"
      ? { profileOverride: { sources: ["BluRay"] } } : {}) };
    keepDraft("/quality/tmdb:438631", draft);
    await readQualityScreen();

    expect(await saves.at(-1)!()).toBe(true);
    keepDraft("/quality/tmdb:438631", {});

    expect(vi.mocked(saveProfile).mock.calls.map(([, key, sent]) => [key, sent])).toEqual([["tmdb:438631", parts]]);
  });
});

describe("what one follow alone changes in the profile", () => {
  const KEPT = { ...DUNE, addedAt: 1, profileOverride: { sources: ["BluRay"], prefers: { resolution: "1080p" } } };

  it("is drawn as the server holds it, and offers the way back to the profile", async () => {
    route.name = "tmdb:438631";
    held.follow = KEPT;
    const { html, text } = await readQualityScreen();

    expect(checked(html, "data-qkeep")).toEqual(["sources:BluRay"]);
    expect(checked(html, "data-qfirst").filter((one) => !one.endsWith(":"))).toEqual(["resolution:1080p"]);
    expect(html).toContain("data-profile-reset");
    expect(text).toContain("BluRay seulement · 1080p d'abord"); // french-ok: screens.profile.only and .first
    expect(html).toMatch(/<button[^>]*data-save-profile=""[^>]*disabled=""/);
  });

  it("is a change to save once it is ticked, and once it is cleared", async () => {
    const { keepDraft } = await import("../../lib/screen-draft");
    route.name = "tmdb:438631";
    held.follow = KEPT;
    for (const override of [{}, { ...KEPT.profileOverride, codecs: ["x264"] }]) {
      keepDraft("/quality/tmdb:438631", { override });
      expect((await readQualityScreen()).html).not.toMatch(/data-save-profile=""[^>]*disabled/);
    }
    // THE LIST CANNOT TELL WHAT A RESTRICTION KEEPS, SAVED OR NOT: no figure is made up for it.
    releases.data = [{ resolution: "1080p" }];
    expect((await readQualityScreen()).text).toContain(i18next.t("screens.profile.countedAtSearch"));
    keepDraft("/quality/tmdb:438631", {});
    expect((await readQualityScreen()).text).toContain(i18next.t("screens.profile.countedAtSearch"));
    held.follow = { ...KEPT, profileOverride: { prefers: { resolution: "1080p" } } };
    expect((await readQualityScreen()).text).not.toContain(i18next.t("screens.profile.countedAtSearch"));
  });

  it("offers no way back where the follow is the profile's own", async () => {
    route.name = "tmdb:438631";
    held.follow = { ...DUNE, ownQuality: null };
    expect((await readQualityScreen()).html).not.toContain("data-profile-reset");
  });

  it("says that a MULTi naming no dubbing is refused where the title keeps to one", async () => {
    route.name = "tmdb:438631";
    held.follow = { ...DUNE, profileOverride: { tracks: ["VFF"] } };
    expect((await readQualityScreen()).text).toContain(i18next.t("screens.profile.bareMulti"));
    held.follow = { ...DUNE, profileOverride: { tracks: ["VFF", "MULTI"] } };
    expect((await readQualityScreen()).text).not.toContain(i18next.t("screens.profile.bareMulti"));
  });
});

describe("the address of a title about to be added", () => {
  it("is its add's page until the server holds its follow, then the follow's", async () => {
    route.name = "tmdb:438631";
    route.search = { title: "Dune", kind: "movie" };
    expect((await readQualityScreen()).html).toContain('data-follow="Dune"');

    // THE FOLLOWS HOLD IT FROM THE TAP, with no date: the page is not the follow's before the server answered it.
    held.follow = { title: "Dune", kind: "movie", ids: { tmdb: "438631" } };
    expect((await readQualityScreen()).html).toContain('data-follow="Dune"');

    held.follow = { ...DUNE, addedAt: 1 };
    const { html } = await readQualityScreen();
    expect(html).not.toContain('data-follow="Dune"');
    expect(html).toContain("data-save-profile");
  });
});

describe("the quality screen opened on the global profile", () => {
  it("names the profile « profil par défaut », not its id", async () => {
    route.name = "global";
    const { note, text } = await readQualityScreen();
    expect(note).toBe("Profil par défaut"); // french-ok: the header's name for the global profile, a title
    expect(text).toContain("tous les suivis"); // french-ok: the global profile's scope line
    expect(text).not.toContain("ce suivi seulement"); // french-ok: the per-follow scope line it must not show
  });

  it("draws the accepted audio the configuration holds, and no control the server cannot store", async () => {
    route.name = "global";
    held.audio = {
      identifier: "acquire:acquire.accepted_audio",
      value: ["VF", "VOSTFR"],
    };
    const { html } = await readQualityScreen();

    expect(checked(html, "data-qaud")).toEqual(["VF", "VOSTFR"]);
    // NO FLOOR AND NO LOCK: the default profile has no such field on the server.
    expect(html).not.toContain("data-qres");
    expect(html).not.toContain("data-qflag");
  });

  it("draws what each audio choice accepts on as many lines as it takes", async () => {
    route.name = "global";
    const { html } = await readQualityScreen();
    const label = /class="([^"]*)\x22[^>]*>VF<small>[^<]*FRENCH\)<\/small>/.exec(html)?.[1];

    expect(label).toBeDefined();
    expect(label).not.toContain("whitespace-nowrap");
  });

  it("draws the edit waiting to be saved, and offers the save only then", async () => {
    route.name = "global";
    const idle = (await readQualityScreen()).html;
    expect(idle).toMatch(/<button[^>]*data-save-profile=""[^>]*disabled=""/);

    held.pending = { value: ["VO"] };
    const { html } = await readQualityScreen();
    expect(checked(html, "data-qaud")).toEqual(["VO"]);
    expect(html).not.toMatch(
      /<button[^>]*data-save-profile=""[^>]*disabled=""/,
    );
  });

  it("draws no control for a role that does not write the configuration", async () => {
    route.name = "global";
    held.rights = false;
    const { html, text } = await readQualityScreen();

    expect(html).not.toContain("data-qaud");
    expect(html).not.toContain("data-save-profile");
    expect(text).toContain("Pistes acceptées : VF."); // french-ok: the read-only line
  });
});

describe("« Enregistrer » on the global profile, beside other settings waiting", () => {
  it("says how many other settings the same press writes", async () => {
    route.name = "global";
    held.pending = { value: ["VF", "VO"] };
    held.waiting = 3;
    const { text, html } = await readQualityScreen();
    expect(html).toContain('data-part="profile/others"');
    expect(text).toContain(i18next.t("screens.profile.othersToo", { count: 2 }));
  });

  it("says nothing of it when the audio is the only edit waiting", async () => {
    route.name = "global";
    held.pending = { value: ["VF", "VO"] };
    held.waiting = 1;
    expect((await readQualityScreen()).html).not.toContain('data-part="profile/others"');
  });
});

describe("the hint under « no floor of mine »", () => {
  it("is no longer than the hints that hold on one line at 320 px", async () => {
    // The label's hint is drawn on one line and clipped past it: a hint longer than the floors' own is cut on
    // a narrow phone, where it read « Le profil par défaut, ou le plancher d'un… ».
    await i18next.changeLanguage("fr");
    const longest = Math.max(
      ...["hint720", "hint1080", "hint2160"].map((key) => i18next.t(`screens.profile.${key}`).length),
    );
    expect(i18next.t("screens.profile.noFloorHint").length).toBeLessThanOrEqual(longest);
  });
});

describe("the quality screen opened on a follow", () => {
  it("is addressed by the follow's key and names it by its title", async () => {
    route.name = "tmdb:438631";
    held.follow = DUNE;
    const { note, text } = await readQualityScreen();

    expect(note).toBe("Dune");
    expect(text).toContain("ce suivi seulement"); // french-ok: the per-follow scope line
    expect(text).not.toContain("tmdb:438631");
  });

  it("draws the caller's own floor as the server holds it, and the floor in force", async () => {
    route.name = "tmdb:438631";
    held.follow = DUNE;
    const { html, text } = await readQualityScreen();

    expect(checked(html, "data-qres")).toEqual(["1080p"]);
    expect(text).toContain("En vigueur : 2160p"); // french-ok: the floor in force
  });

  it("draws no audio track and no lock: a follow stores a floor alone", async () => {
    route.name = "tmdb:438631";
    held.follow = DUNE;
    const { html, text } = await readQualityScreen();

    expect(html).not.toContain("data-qaud");
    expect(html).not.toContain("data-qflag");
    expect(text).not.toContain("Deux verrous"); // french-ok: the heading of the two switches nothing stored
  });

  it("offers the VOSTFR exception of this follow alone, unticked while the follow keeps the common rule", async () => {
    route.name = "tmdb:438631";
    held.follow = DUNE;
    const plain = await readQualityScreen();
    expect(plain.html).toMatch(/<button[^>]*aria-checked="false"[^>]*data-qexception=""/);
    expect(plain.html).toContain('data-part="profile/changes">2160p ou mieux<'); // french-ok: the floor in force alone

    held.follow = { ...DUNE, subtitlesAccepted: true };
    const excepted = await readQualityScreen();
    expect(excepted.html).toMatch(/<button[^>]*aria-checked="true"[^>]*data-qexception=""/);
    expect(excepted.html).toContain('data-part="profile/changes">2160p ou mieux · VOSTFR acceptée<'); // french-ok: both
  });

  it("offers an Admin who did not ask for it the exception, and no floor the server would refuse", async () => {
    route.name = "tmdb:438631";
    held.follow = DUNE;
    held.requester = false;
    const admin = await readQualityScreen();
    expect(admin.html).toContain("data-qexception");
    expect(admin.html).toContain("data-save-profile");
    expect(admin.html).not.toContain("data-qres");
    expect(admin.text).toContain(i18next.t("screens.profile.floorNotOwn"));

    held.own = false;
    const stranger = await readQualityScreen();
    expect(stranger.html).not.toContain("data-qexception");
    expect(stranger.html).not.toContain("data-save-profile");
    expect(stranger.text).toContain(i18next.t("screens.profile.notOwn"));
  });

  it("carries an act on « Enregistrer », never a sentence", async () => {
    route.name = "tmdb:438631";
    held.follow = DUNE;
    const { html } = await readQualityScreen();

    expect(html).toContain("data-save-profile");
    expect(html).not.toContain("data-toast");
    expect(html).not.toContain("Profil enregistré"); // french-ok: the sentence said over nothing sent
  });

  it("draws no control for a medium nothing follows", async () => {
    route.name = "Dune";
    const { html, text } = await readQualityScreen();

    expect(html).not.toContain("data-qres");
    expect(html).not.toContain("data-save-profile");
    expect(text).toContain("de plancher à régler"); // french-ok: the reason no floor is offered
  });

  it("picks no follow when several carry the title it was opened at", async () => {
    route.name = "Dune";
    held.ambiguous = true;
    const { html, text } = await readQualityScreen();

    expect(html).not.toContain("data-qres");
    expect(text).toContain("Plusieurs suivis portent ce titre"); // french-ok: the reason no floor is offered
  });
});

// « Candidats retenus » prints no fraction over an empty list (row 786, item g).
//
// WHAT MAKES THIS NON-VACUOUS. A card said « des releases existent, aucune ne passe le profil » and its quality page
// « Candidats retenus par ce profil 0 sur 0 »: the list is the candidates on record, empty here, and « 0 sur 0 » read
// as a search that found nothing.
describe("the quality screen's count of kept candidates", () => {
  const LABEL = "Candidats retenus par ce profil"; // french-ok: the row's label
  const NONE = "aucun candidat listé"; // french-ok: the words for an empty list

  it("says no candidate is listed, never « 0 sur 0 »", async () => {
    route.name = "Dune";
    // A FOLLOW STANDS: the count is a follow's fact, and a medium no follow carries draws none.
    held.follow = DUNE;
    releases.data = [];
    const { text } = await readQualityScreen();
    expect(text).toContain(`${LABEL}${NONE}`);
    expect(text).not.toContain("0 sur 0"); // french-ok: the fraction it must not print
  });

  it("counts the candidates at or above the floor the server holds", async () => {
    route.name = "tmdb:438631";
    held.follow = DUNE;
    releases.data = [
      { resolution: "1080p", language: "VF" },
      { resolution: "720p", language: "VO" },
    ];
    const { text } = await readQualityScreen();
    expect(text).toContain(`${LABEL}1 sur 2`); // french-ok: the rendered fraction
    expect(text).not.toContain(NONE);
  });

  it("prints no figure while the read is out", async () => {
    route.name = "Dune";
    releases.data = undefined;
    const { text } = await readQualityScreen();
    expect(text).not.toContain(NONE);
    expect(text).not.toMatch(/\d sur \d/); // french-ok: the fraction's shape
  });
});

// A key no standing follow carries (preprod reading of 2026-12-26, /quality/tvdb:77041): the bar read « profil par
// défaut », « Candidats retenus par ce profil » stayed empty for ever, and the scope and the rule note spoke of a
// follow that does not exist.
describe("the quality screen opened on a key no follow carries", () => {
  it("names no default profile, and says nothing of a follow that does not exist", async () => {
    route.name = "tvdb:1";
    held.follow = undefined;
    releases.data = undefined;
    const { note, text } = await readQualityScreen();
    expect(note).toBe(i18next.t("screens.profile.unknownMedium"));
    expect(note).not.toBe(i18next.t("screens.profile.defaultProfile"));
    expect(text).toContain(i18next.t("screens.profile.notFollowed"));
    expect(text).not.toContain(i18next.t("screens.profile.scopeThisFollow"));
    expect(text).not.toContain(i18next.t("screens.profile.candidatesKept"));
    expect(text).not.toContain(i18next.t("screens.profile.rulenote"));
  });

  it("keeps its facts for a follow that stands", async () => {
    route.name = "tmdb:438631";
    held.follow = DUNE;
    const { text } = await readQualityScreen();
    expect(text).toContain(i18next.t("screens.profile.scopeThisFollow"));
    expect(text).toContain(i18next.t("screens.profile.rulenote"));
  });
});

// The operator, preprod, 2026-12-26: an act must not look as though the tap was not taken.
describe("« Enregistrer », while its write is out", () => {
  /** The save action's markup. */
  async function action(saving: boolean): Promise<string> {
    await i18next.changeLanguage("fr");
    const { SaveAction } = await import("./quality-screen");
    return renderToStaticMarkup(createElement(SaveAction, { offered: true, saving, outcome: null, onSave: () => undefined }));
  }

  it("says the write under way on the button, which takes no second press", async () => {
    const busy = await action(true);

    expect(busy).toContain("Enregistrement…"); // french-ok: the rendered words
    expect(busy).toContain('disabled=""');
    expect(busy).toContain('aria-busy="true"');
  });

  it("offers « Enregistrer » again once the write is answered", async () => {
    const idle = await action(false);

    expect(idle).toContain("Enregistrer"); // french-ok: the rendered words
    expect(idle).not.toContain("Enregistrement…"); // french-ok: the rendered words
    expect(idle).not.toContain('disabled=""');
  });
});

// The residue the preprod reading of 2026-12-26 still found: the page of a medium nothing follows opened with « Ce
// suivi règle une chose… » above « Ce média n'est pas suivi », and its bar read « Média non suivi » by key and the
// medium's name by title.
describe("the quality screen of a medium nothing follows, by key and by title", () => {
  it.each(["tvdb:77041", "The Dick Van Dyke Show"])("speaks of no follow and is titled one way at %s", async (address) => {
    route.name = address;
    held.follow = undefined;
    const { note, text } = await readQualityScreen();
    expect(text).not.toContain(i18next.t("screens.profile.followNote"));
    expect(note).toBe(i18next.t("screens.profile.unknownMedium"));
  });

  it("keeps the follow's note for a follow that stands", async () => {
    route.name = "tmdb:438631";
    held.follow = DUNE;
    const { note, text } = await readQualityScreen();
    expect(text).toContain(i18next.t("screens.profile.followNote"));
    expect(note).toBe("Dune");
  });
});

// A read the server refused left the screen blank, or grey, with nothing to press.
describe("the quality screen over a read that failed", () => {
  it("says the follows could not be read, and offers to ask again", async () => {
    route.name = "tvdb:77041";
    held.follow = undefined;
    held.failure = new Error("refused");
    try {
      const { text } = await readQualityScreen();
      expect(text).toContain(i18next.t("surfaces.error.retry"));
    } finally {
      held.failure = undefined;
    }
  });

  it("says the audio setting could not be read, and offers to ask again", async () => {
    route.name = "global";
    const kept = held.audio;
    held.audio = null;
    try {
      const { text } = await readQualityScreen();
      expect(text).toContain(i18next.t("screens.profile.audioSubject"));
      expect(text).toContain(i18next.t("surfaces.error.retry"));
    } finally {
      held.audio = kept;
    }
  });
});

describe("the quality screen of a season asked once", () => {
  it("draws the same choices and save, in the request's own words", async () => {
    route.name = "tvdb:4242";
    held.follow = { ...DUNE, title: "Nebula", kind: "show", ids: { tvdb: 4242 } };
    held.request = true;

    const { text, html } = await readQualityScreen();

    expect(html).toContain("data-save-profile");
    expect(checked(html, "data-qres")).toEqual(["1080p"]);
    for (const key of ["requestNote", "scopeThisRequest", "requestRulenote"])
      expect(text).toContain(i18next.t(`screens.profile.${key}`));
    expect(text).not.toContain(i18next.t("screens.profile.followNote"));
    expect(text).not.toContain(i18next.t("screens.profile.scopeThisFollow"));
  });
});

describe("the add address of a season asked once", () => {
  const ASKED = { ...DUNE, title: "Nebula", kind: "show", ids: { tvdb: 4242 }, addedAt: 0, profileOverride: { sources: ["BluRay"] } };

  /** The page reached from « Choisir le profil » of a show a season of which was asked once. */
  async function addPage(follow: typeof ASKED | undefined, requester: boolean) {
    route.name = "tvdb:4242";
    route.search = { title: "Nebula", kind: "show" };
    held.follow = follow;
    held.request = follow !== undefined;
    held.requester = requester;
    const page = await readQualityScreen();
    expect(page.html).toContain('data-follow="Nebula"');
    expect(page.html).not.toContain("data-save-profile");
    expect(page.html).not.toMatch(/data-follow="Nebula"[^>]*disabled/);
    return page;
  }

  it("keeps the follow with a profile for its asker, over the request's own choices", async () => {
    const { html, text } = await addPage(ASKED, true);

    expect(checked(html, "data-qres")).toEqual(["1080p"]);
    expect(text).toContain("BluRay seulement"); // french-ok: screens.profile.only
    // UNCHANGED, NOTHING IS SENT: the request's row keeps what it holds.
    expect(html).not.toContain("data-follow-profile");
  });

  it("sends what the asker takes back, cleared", async () => {
    const { keepDraft } = await import("../../lib/screen-draft");
    keepDraft("/quality/tvdb:4242", { floor: null, override: {} });
    const { html } = await addPage(ASKED, true);
    keepDraft("/quality/tvdb:4242", {});

    expect(html).toContain('data-follow-profile="{&quot;floor&quot;:null,&quot;override&quot;:{}}"');
  });

  it("offers another member who sees the request their own resolution, the rest read as in force", async () => {
    // Another's floor is read as nobody's own: `ownQuality` is the reader's.
    const { html, text } = await addPage({ ...ASKED, ownQuality: undefined as unknown as string }, false);

    expect(checked(html, "data-qres")).not.toContain("1080p");
    expect(text).toContain("BluRay seulement"); // french-ok: screens.profile.only
    expect(html).not.toContain("data-qkeep");
  });

  it("offers the follow to a member who sees only their own", async () => {
    await addPage(undefined, false);
  });
});
