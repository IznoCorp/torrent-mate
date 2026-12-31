// A release named « FRENCH » that holds no French: the question its journey asks, its two answers, and what a card says
// of files it cannot be sure of.
//
// WHAT MAKES THIS NON-VACUOUS. The sheet's blocks, the acts and the confirmation are read over a served card: before, the
// file was filed and nothing said anything of it.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { QueueCard } from "../../lib/engine-queue";
import { reasonInWords, shortReasonInWords } from "../../lib/reasons";
import type { Action, PanelCache } from "../../ui/panel/contract";
import type { FollowFacts } from "./follow-facts";
import type { MediumCard } from "./card-markup";

type Dialog = { heading: string; body: { runs: { text: string }[] }[]; actions: { text: string; run?: () => Promise<void> }[] };

const world = vi.hoisted(() => ({
  verbs: new Map<string, (subject: string, element?: HTMLElement) => Promise<void> | void>(),
  toasts: [] as string[],
  sent: [] as unknown[],
  dialogs: [] as Dialog[],
  card: undefined as unknown,
  watched: 0,
  closed: 0,
  rights: true,
  refusal: null as unknown,
  held: false,
}));

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: { redraw: () => undefined, close: () => void (world.closed += 1) }, screens: undefined, redraw: () => undefined,
  dialog: { open: (asked: Dialog) => world.dialogs.push(asked) },
  toast: { show: ({ message }: { message: string }) => world.toasts.push(message) },
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "" }),
  useStoreContent: () => 0,
  store: { read: () => ({ state: { scen: "" } }), touch: () => undefined },
}));
vi.mock("../../lib/account", async (original) => ({
  ...(await original<typeof import("../../lib/account")>()),
  heldRights: () => ({ forbidden: [], holds: () => world.rights, holdsAny: () => world.rights, id: "account-1" }),
}));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, run: (subject: string, element?: HTMLElement) => Promise<void>) => world.verbs.set(name, run),
}));
vi.mock("../../lib/query-client", async (original) => {
  const real = await original<typeof import("../../lib/query-client")>();
  return { ...real, send: async (method: string, address: string, body: unknown) => {
    world.sent.push([method, address, body]);
    if (world.held) return real.HELD;
    if (world.refusal !== null) throw world.refusal;
    return { queued: false, runUid: "run-1" };
  } };
});
vi.mock("./journey-reblock", () => ({ watchForReblock: () => void (world.watched += 1) }));
vi.mock("../../lib/queue", async (original) => ({
  ...(await original<typeof import("../../lib/queue")>()),
  servedCardOfJourney: async () => world.card,
}));

const { producerFor } = await import("../../ui/panel/contract");
await import("./panel-journey");
const { primaryAction, secondaryActions } = await import("./follow-actions");
const { installAudioVerbs } = await import("./audio-verbs");
const { askedOutcomes, forgetAskedOutcomes } = await import("../../lib/asked-outcomes");
const { panelOpened } = await import("../../lib/panel-opening");
const { mediumCardMarkup } = await import("./card-markup");

const TITLE = "An Invented Show";
const RELEASE = "An.Invented.Show.S01.FRENCH.1080p.WEB-GRP";
const FACTS = { name: TITLE, release: RELEASE, accepted: ["VF"], found: ["en", "ja"], episodes: [] as string[] };
const asked = (more: object = {}) => ({ code: "step.verify.audio_missing" as const, params: { ...FACTS, ...more } });
const CARD = {
  title: TITLE, acquisitionId: "acquisition-41", journeyId: "journey-41", mediaId: "medium-41", ids: { tvdb: 41 },
  kind: "show", poster: null, failedStep: "verify", failedReason: asked(),
  ladder: [{ rung: "identified", state: "blocked", at: 1790000000, reason: "step_error", resumes: "hand" }],
} as unknown as QueueCard;
const READ = { audio: "unknown", accepted: ["VF"], found: [], episodes: [] };

/** The blocks of the journey's sheet over the card. */
function blocksOver(card: Record<string, unknown> = {}) {
  const served = { ...CARD, ...card };
  const cache: PanelCache = {
    held: <Result>(key: readonly unknown[]) => {
      if (String(key[0]) === "/api/v1/acquisition/journeys") return served.ladder as Result;
      if (String(key[0]) === "/api/v1/acquisition/to-handle") return { arrivals: [], inFlight: [], blocked: [served], takeable: [] } as Result;
      return undefined;
    },
  };
  return (producerFor("ladder")!("acquisition-41", cache)?.blocs ?? []).flatMap((block) => (block == null ? [] : [block]));
}

/** The verbs the sheet offers. */
function verbsOver(card?: Record<string, unknown>): string[] {
  const block = blocksOver(card).find((one) => one.type === "actions") as unknown as { actions: (Action | null)[] };
  return block.actions.flatMap((act) => Object.keys(act?.target ?? {}).slice(0, 1));
}

/** What the sheet says over the card. */
const notesOver = (card?: Record<string, unknown>) => blocksOver(card).flatMap((one) => (one.type === "note" ? [one.text] : []));

/** Taps an act of the sheet. */
const tap = async (verb: string) => world.verbs.get(verb)?.(TITLE, { dataset: { journeyId: "journey-41" } } as unknown as HTMLElement);

/** The words a card draws, tags out. */
const drawn = (more: object) => mediumCardMarkup({ ...CARD, failedStep: undefined, failedReason: undefined, ...more } as unknown as MediumCard)
  .replace(/<[^>]*>/g, " ").replace(/&#x27;/g, "'");

beforeEach(async () => {
  Object.assign(world, { rights: true, refusal: null, held: false, watched: 0, closed: 0, card: CARD });
  for (const list of [world.toasts, world.sent, world.dialogs]) list.length = 0;
  await i18next.changeLanguage("fr");
  forgetAskedOutcomes();
  installAudioVerbs({ refetchQueries: async () => undefined } as never);
});

describe("the question", () => {
  it("says what was asked and what the file holds, in words, then the way out", () => {
    const said = reasonInWords(asked());
    // The language names are the browser's own, in the reader's language.
    const way = "Gardez-le tel quel, ou cherchez une autre version"; // french-ok: the rendered words
    for (const word of [TITLE, i18next.t("surfaces.card.tracks.asked.VF"), "anglais, japonais", way]) expect(said).toContain(word); // french-ok: the rendered words
    expect(notesOver()).toContain(said);
  });

  it("names the episodes it is about, on the card too", () => {
    const some = asked({ episodes: ["S01E02", "S01E04"] });
    expect(reasonInWords(some)).toContain("S01E02, S01E04");
    expect(shortReasonInWords(some)).toContain("S01E02, S01E04");
    expect(shortReasonInWords(asked())).toBe(i18next.t("reasons.short.step.verify.audio_missing.unknown"));
  });

  it("offers its two answers in place of a relaunch that would ask the same again", () => {
    expect(verbsOver()).toEqual(expect.arrayContaining(["audio-keep", "audio-replace"]));
    expect(verbsOver()).not.toContain("journey-requeue");
    expect(verbsOver()).not.toContain("journey-rescrape");
    // Stopped on anything else, the passage is scraped again as before.
    expect(verbsOver({ failedReason: { code: "step.verify.blocked", params: {} } })).toContain("journey-rescrape");
  });

  it.each([
    ["shared", ["S01E02"]], ["shared", []], ["given_up", ["S01E02"]], ["unnumbered", ["Bonus.mkv"]],
  ])("offers no other release where none can be looked for, and says why: %s %j", (request, episodes) => {
    const stopped = { failedReason: asked({ request, episodes }) };
    expect(verbsOver(stopped)).toContain("audio-keep");
    expect(verbsOver(stopped)).not.toContain("audio-replace");
    const said = reasonInWords(asked({ request, episodes }));
    expect(said).not.toContain("step.verify");
    expect(said).not.toBe(reasonInWords(asked({ episodes })));
  });

  it("offers no other release once the request is closed, and says so", () => {
    const closed = { failedReason: asked({ request: "closed" }) };
    expect(verbsOver(closed)).toContain("audio-keep");
    expect(verbsOver(closed)).not.toContain("audio-replace");
    expect(notesOver(closed).join(" ")).toContain("aucune autre version ne sera cherchée"); // french-ok: the rendered words
  });

  it.each([
    [{}, true], [{ episodes: ["S01E02"] }, true], [{ request: "closed" }, false], [{ request: "shared", episodes: ["S01E02"] }, false],
  ])("asks the same of a broken video, which a relaunch may read again: %j", (more, other) => {
    const reason = { code: "step.verify.video_broken" as const, params: { name: TITLE, release: RELEASE, episodes: [], ...more } };
    const verbs = verbsOver({ failedReason: reason });
    expect(verbs).toEqual(expect.arrayContaining(["audio-keep", "journey-requeue"]));
    expect(verbs.includes("audio-replace")).toBe(other);
    for (const words of [reasonInWords(reason), shortReasonInWords(reason)]) {
      expect(words).toContain("vide, illisible ou coupée"); // french-ok: the rendered words
      if ("episodes" in more) expect(words).toContain("S01E02");
    }
  });

  it.each([[{ request: "closed" }, true], [{ request: "given_up" }, true], [{}, false], [{ request: "shared", others: 0 }, false]])(
    "files the other episodes of a pack without its broken one: %j", (more, leave) => {
      const params = { name: TITLE, release: RELEASE, episodes: ["S01E02"], others: 2, ...more };
      const reason = { code: "step.verify.video_broken" as const, params };
      const verbs = verbsOver({ failedReason: reason });
      expect(verbs.includes("audio-leave")).toBe(leave);
      // Where another release can be looked for, that answer files them.
      expect(verbs.includes("audio-replace")).toBe(!("request" in more));
      const others = i18next.t("reasons.step.verify.video_brokenOthers");
      expect(reasonInWords(reason).includes(others)).toBe(params.others > 0);
    });

  it.each([[[]], [["S01E02"]]])("says that a part of the file is empty, in place of the plain words: %j", (episodes) => {
    const reason = { code: "step.verify.video_broken" as const, params: { name: TITLE, release: RELEASE, episodes, cause: "empty_part" } };
    for (const words of [reasonInWords(reason), shortReasonInWords(reason)]) expect(words).toContain("une partie de ce fichier est vide"); // french-ok: the rendered words
  });

  it.each(["outlasted", "seconds"])("has its own words for a video that is not cut: %s", (cause) => {
    const reason = { code: "step.verify.video_broken" as const, params: { name: TITLE, release: RELEASE, episodes: [], cause } };
    for (const words of [reasonInWords(reason), shortReasonInWords(reason)]) expect(words).toContain(i18next.t(`reasons.videoDamage.${cause}`));
  });

  it("offers nothing to an account that may not answer", () => {
    world.rights = false;
    expect(verbsOver()).not.toContain("audio-keep");
  });

  it.each([
    [{}, "video_brokenHeldAgain", true, false],
    [{ request: "closed" }, "video_brokenHeldNoOther", false, false],
    [{ request: "closed", episodes: ["S01E02"], others: 2 }, "video_brokenHeldNoOther", false, true],
  ])("never offers to keep a broken video whose work the library holds, and says why: %j", (more, way, other, leave) => {
    const params = { name: TITLE, release: RELEASE, episodes: [] as string[], held: "library", ...more };
    const reason = { code: "step.verify.video_broken" as const, params };
    const verbs = verbsOver({ failedReason: reason });
    expect(verbs).toContain("journey-requeue");
    expect(["audio-keep", "audio-replace", "audio-leave"].map((verb) => verbs.includes(verb))).toEqual([false, other, leave]);
    const said = reasonInWords(reason);
    expect(said).toContain(i18next.t(`reasons.step.verify.${way}`));
    expect(said).toContain("n'en prend jamais la place"); // french-ok: the rendered words
    expect(said.includes("S01E02")).toBe(params.episodes.length > 0);
    expect(said.includes(i18next.t("reasons.step.verify.video_brokenOthers"))).toBe(leave);
  });

  it("leads the card's own panel to the journey the choice is made in", () => {
    const facts = { follow: { title: TITLE }, tunnelError: true, asksAudio: true, journeyId: "journey-41", journey: "acquisition-41" };
    const lead = primaryAction(facts as unknown as FollowFacts, { holds: () => true, holdsAny: () => true } as never);
    expect([lead?.text, lead?.target?.journey]).toEqual([i18next.t("screens.acquisition.todoAudioFoot"), "acquisition-41"]);
  });
});

// WHAT MAKES THIS NON-VACUOUS. The same film too short, twice: its reason names the release only where the server takes the answer.
describe("a film far too short", () => {
  const short = (more: object) => ({ code: "step.scrape.piece_held" as const, params: { name: TITLE, file: "f.mkv", cause: "short", minutes: 12, expected: 120, ...more } });
  const everyRight = { holds: () => true, holdsAny: () => true } as never;

  it.each([[{ release: RELEASE }, true], [{}, false]])("offers another version, and no choice to keep it: %j", (more, offered) => {
    const verbs = verbsOver({ kind: "movie", failedStep: "scrape", failedReason: short(more) });
    expect(verbs.includes("audio-replace")).toBe(offered);
    expect(verbs).toContain("journey-requeue");
    expect(verbs).not.toContain("audio-keep");
  });

  it.each([[true, "audio-replace"], [false, "journey-requeue"]])("leads its own panel with it, and picks no release: %s", (asksAnother, verb) => {
    const facts = {
      follow: { title: TITLE, kind: "movie", status: "searching" }, isFilm: true, isFollowed: true, tunnelError: true,
      asksAnother, holdsTooShort: true, journeyId: "journey-41", journey: "acquisition-41",
    } as unknown as FollowFacts;
    expect(primaryAction(facts, everyRight)?.target).toMatchObject({ [verb]: TITLE });
    const opensReleases = (one: FollowFacts) => secondaryActions(one).some((act) => act?.target?.releases !== undefined);
    expect([opensReleases(facts), opensReleases({ ...facts, holdsTooShort: false })]).toEqual([false, true]);
  });

  it("sends the answer once confirmed", async () => {
    world.card = { ...CARD, kind: "movie", failedStep: "scrape", failedReason: short({ release: RELEASE }) } as never;
    await tap("audio-replace");
    expect(world.sent).toEqual([]);
    await world.dialogs[0].actions[0].run?.();
    expect(world.sent).toEqual([["POST", "/api/v1/acquisition/journeys/journey-41/audio", { answer: "replace" }]]);
  });
});

describe("the answer", () => {
  it("keeps the file at once", async () => {
    await tap("audio-keep");
    expect(world.sent).toEqual([["POST", "/api/v1/acquisition/journeys/journey-41/audio", { answer: "keep" }]]);
    expect(world.toasts).toEqual([i18next.t("verbs.audio.keepAsked")]);
    expect(world.watched).toBe(1);
  });

  it("files the other episodes of a pack at once", async () => {
    await tap("audio-leave");
    expect(world.sent).toEqual([["POST", "/api/v1/acquisition/journeys/journey-41/audio", { answer: "leave" }]]);
    expect(world.toasts).toEqual([i18next.t("verbs.audio.leaveAsked")]);
    expect(world.watched).toBe(1);
  });

  it("sends nothing before the other release is confirmed, and says which files go and that it is searched at once", async () => {
    world.card = { ...CARD, failedReason: asked({ episodes: ["S01E02"] }) };
    panelOpened();
    await tap("audio-replace");
    expect(world.sent).toEqual([]);
    const [open] = world.dialogs;
    const said = open.body.flatMap((one) => one.runs.map((run) => run.text)).join(" ");
    for (const word of ["S01E02", RELEASE, i18next.t("panels.follow.searchNow")]) expect(said).toContain(word);

    await open.actions[0].run?.();
    expect(world.sent).toEqual([["POST", "/api/v1/acquisition/journeys/journey-41/audio", { answer: "replace" }]]);
    expect(world.toasts).toEqual([i18next.t("verbs.audio.replaceAsked")]);
    // What is watched for is the search it asks, and it is owed on this device until it is said.
    expect(world.watched).toBe(1);
    expect(askedOutcomes()["journey-41"]).toMatchObject({ kind: "replace", title: TITLE });
    // The sheet offered two choices that are answered: it closes, and offers none again.
    expect(world.closed).toBe(1);
  });

  it("asks nothing where the question was answered since the panel opened", async () => {
    world.card = { ...CARD, failedReason: undefined };
    await tap("audio-replace");
    expect(world.dialogs).toEqual([]);
    expect(world.toasts).toEqual([i18next.t("refusals.journey.audio_not_awaited")]);
  });

  it("says why the server refused it", async () => {
    world.refusal = { status: 409, title: "", detail: "", code: "journey.audio_not_awaited" };
    await tap("audio-keep");
    expect(world.toasts).toEqual([i18next.t("refusals.journey.audio_not_awaited")]);
  });

  it("is said asked, never kept, while nothing reached the server", async () => {
    world.held = true;
    await tap("audio-keep");
    expect(world.toasts).toEqual([i18next.t("verbs.audio.keepHeld")]);
  });
});

describe("what a card says of its files", () => {
  const say = (key: string, facts: Record<string, string> = {}) => i18next.t(`surfaces.card.tracks.${key}`, facts);

  it("says a language nothing names as unknown, never as missing", () => {
    expect(drawn({ tracksRead: READ })).toContain(say("unknown"));
    expect(drawn({ tracksRead: { ...READ, episodes: ["S01E02"] } })).toContain(say("unknownEpisodes", { episodes: "S01E02" }));
    expect(notesOver({ failedReason: undefined, failedStep: undefined, tracksRead: READ })).toContain(say("unknown"));
  });

  it("says what the file names where another of its tracks names nothing", () => {
    expect(drawn({ tracksRead: { ...READ, found: ["en"] } })).toContain("le fichier dit seulement anglais"); // french-ok: the rendered words
  });

  it("says a medium added by hand, or kept, without the audio asked", () => {
    expect(drawn({ tracksRead: { ...READ, audio: "absent", found: ["en"] } })).toContain("le fichier contient anglais"); // french-ok: the rendered words
  });

  it("says a resolution lower than announced", () => {
    const lower = { ...READ, audio: "present", announcedResolution: "2160p", realResolution: "1080p" };
    expect(drawn({ tracksRead: lower })).toContain(say("lower", { announced: "2160p", real: "1080p" }));
  });

  it("closes the reason's sentence before its own", () => {
    const lower = { ...READ, audio: "present", announcedResolution: "1080p", realResolution: "720p" };
    const short = i18next.t("reasons.short.step.verify.audio_missing.unknown");
    expect(drawn({ failedStep: "verify", failedReason: asked(), tracksRead: lower }))
      .toContain(`${short}. ${say("lower", { announced: "1080p", real: "720p" })}`);
  });

  it("does not say the audio twice on a card that asks about it", () => {
    const both = { failedStep: "verify", failedReason: asked(), tracksRead: { ...READ, audio: "absent", found: ["en"] } };
    expect(drawn(both)).not.toContain("le fichier contient anglais"); // french-ok: the rendered words
  });
});
