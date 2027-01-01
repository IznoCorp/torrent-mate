// B-679: the delete flow says what production will say — never « simulation ».
//
// WHAT MAKES THIS NON-VACUOUS. The words are read from what the dialog is handed
// (`dialog.open`) and what the toast is handed (`toast.show`) after the confirming
// action RUNS, for the three confirmations (one title, a followed title, a
// selection); the removal itself is the layer's, asked with each row's identity.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import type { DialogDescriptor } from "../../ui/dialog/contract";
import { freezeClock } from "../../lib/clock";
import type { MediaRef } from "../../lib/membership";
import { timeOfDay } from "../../lib/clock";

const opened: DialogDescriptor[] = [];
const said: string[] = [];
const removed: string[][] = [];
const removedRefs: string[][] = [];
// THE ROWS EACH IDENTITY NAMES, as the membership read by ref would answer: two
// for the seed's duplicate, none for an identity the library no longer holds.
const ROWS: Record<string, number> = { "tvdb:78804": 2, "tvdb:gone": 0 };
const stopped: string[] = [];
let followed: string[] = [];
let sharing: Record<string, { others: string; mine: boolean }> = {};
/** Whether they were read, and how many times the dialog had them read. */
let followsRead = true;
let asked = 0;
// Those of them that are films filed since they were asked.
let brought: string[] = [];
// Whether the scheduler says a search is scheduled; undefined while its answer is unread.
let scheduled: boolean | undefined;
// WHAT THE LAYER KEEPS, by `provider:providerId`, and why — every other medium goes.
let kept: Record<string, { reason: string; owedUntil: number | null; tracker?: string | null }> = {};
// Whether the network holds the request back rather than sending it.
let held = false;
const HELD = Symbol("held");

vi.mock("../../lib/query-client", () => ({
  HELD,
  quietWhenCancelled: () => undefined,
  sharedQueryClient: {
    ensureQueryData: async () => undefined,
    // THE FILES READ is not under test here (`delete-dialog-figures.test.ts` is): it answers nothing.
    fetchQuery: async () => undefined,
    getQueryData: (key: string[]) =>
      key[0] === "ref" ? { rows: ROWS[key[1]] ?? 1, inLibrary: (ROWS[key[1]] ?? 1) > 0 } : undefined,
  },
}));
vi.mock("../../lib/membership", async (original) => ({
  ...await original<typeof import("../../lib/membership")>(),
  membershipByRefQuery: (ref: MediaRef) => ({ queryKey: ["ref", `${ref.provider}:${ref.providerId}`] }),
}));
vi.mock("../../lib/store-access", () => ({ store: { write: () => undefined } }));
vi.mock("./queries", () => ({
  libraryIncompleteQuery: { queryKey: ["incomplete"] },
  // The media the layer was asked to delete, each by the identity its row carried.
  // Each answered as the layer would: deleted, or kept with its reason.
  deleteLibraryItems: async (doomed: { title: string; ref: MediaRef }[]) => {
    removed.push(doomed.map((one) => one.title));
    removedRefs.push(doomed.map((one) => `${one.ref.provider}:${one.ref.providerId}`));
    if (held) return HELD;
    return doomed.map((one) => {
      const why = kept[`${one.ref.provider}:${one.ref.providerId}`];
      return why
        ? { ref: one.ref, outcome: "kept", reason: why.reason, owedUntil: why.owedUntil, tracker: why.tracker ?? null, foldersOfAnotherMedium: [] }
        : { ref: one.ref, outcome: "deleted", reason: null, owedUntil: null, tracker: null, foldersOfAnotherMedium: [] };
    });
  },
}));
vi.mock("../../lib/shell-doors", () => ({
  redraw: () => undefined,
  dialog: { open: (descriptor: DialogDescriptor) => opened.push(descriptor) },
  toast: {
    // THE OUTCOMES: the standing sentence saying an act is in progress is read by `lib/act-taken.test.ts`.
    show: ({ message, standing }: { message: string; standing?: boolean }) => void (standing || said.push(message)),
  },
  // Each follow, and each row of a medium, carry one identifier: the one its title without a folder's year makes.
  get followedMedia() {
    return () => followsRead ? followed.map((title) => ({
      title, kind: "show", ids: { tvdb: `id-${title}` }, filedSinceAsked: brought.includes(title),
    })) : undefined;
  },
  readFollows: async () => { asked += 1; },
  stopFollow: (key: string) => stopped.push(key.replace("tvdb:id-", "")),
  othersFollowing: (key: string) => sharing[key.replace("tvdb:id-", "")] ?? null,
  get searchScheduled() {
    return () => scheduled;
  },
}));

/** A medium a row was drawn with: its title and an identity of its own. */
function row(title: string, providerId = `id-${title.replace(/ \(\d{4}\)$/, "")}`, provider = "tvdb") {
  return { title, ref: { provider, providerId } as MediaRef };
}

/** The doomed media of a list of titles, each under its own identity. */
function rows(...titles: string[]) {
  return titles.map((title) => row(title));
}

/** Doctor Who, the seed's duplicate: two rows, one TVDB id. */
const DUPLICATE = row("Doctor Who", "78804");

const { openDeleteDialog } = await import("./delete-dialog");

/** Every sentence a descriptor says, whatever the block. */
function wordsOf(descriptor: DialogDescriptor): string[] {
  const words = [descriptor.heading, ...descriptor.actions.map((action) => action.text)];
  for (const block of descriptor.body) {
    if (block.type === "paragraph") words.push(...block.runs.map((run) => run.text));
    else if (block.type === "manifest") words.push(...block.entries.flatMap((e) => [e.text, e.value]));
    else if (block.type === "warning") words.push(block.strong, block.text);
    else words.push(block.label);
  }
  return words;
}

const FORBIDDEN_WORDS = /simulation|0 fichier|aurait|serait/i;

describe("a deletion while the follows could not be read", () => {
  beforeEach(() => { followsRead = false; asked = 0; opened.length = 0; });
  afterEach(() => { followsRead = true; });

  // THE CONFIRMATION SAID NOTHING OF THEM: a followed show went, then came back at the next search.
  it("says that nobody knows whether the show is followed, once they were asked for", async () => {
    await openDeleteDialog(rows("Silo"));
    expect(asked).toBe(1);
    const words = wordsOf(opened[0]);
    expect(words).toContain(i18next.t("verbs.library.delete.followsUnread"));
    expect(words).toContain(i18next.t("verbs.library.delete.followedText"));
  });

  it("says nothing of it once they are read and hold no such show", async () => {
    followsRead = true;
    await openDeleteDialog(rows("Silo"));
    expect(wordsOf(opened[0])).not.toContain(i18next.t("verbs.library.delete.followsUnread"));
  });
});

describe("the library's delete flow", () => {
  beforeEach(() => {
    opened.length = 0;
    said.length = 0;
    removed.length = 0;
    removedRefs.length = 0;
    stopped.length = 0;
    followed = [];
    sharing = {};
    brought = [];
    scheduled = undefined;
    kept = {};
    held = false;
  });

  for (const [label, title, many, followedNow] of [
    ["one title", "Les Animaniacs", undefined, []],
    ["a followed title", "Silo", undefined, ["Silo"]],
    ["a selection", null, ["Les Animaniacs", "Silo"], ["Silo"]],
  ] as const) {
    it(`pretends nothing before or after the act — ${label}`, async () => {
      followed = [...followedNow];
      await openDeleteDialog(rows(...(many ?? [title as string])));
      const descriptor = opened[0];
      expect(wordsOf(descriptor).filter((w) => /simulation/i.test(w))).toEqual([]);
      for (const action of descriptor.actions.filter((a) => a.run)) {
        said.length = 0;
        removed.length = 0;
        await action.run?.();
        expect(removed).toEqual([many ? [...many] : [title]]);
        expect(said.length).toBeGreaterThan(0);
        for (const message of said) expect(message).not.toMatch(FORBIDDEN_WORDS);
      }
    });
  }

  // B-689: « Supprimer et arrêter le suivi » said the follow stopped and stopped
  // nothing — both confirmations removed the same titles and differed only in
  // the sentence, so the sheet went on reading « Suivi : actif ». The follow is
  // stopped under ITS title (« Silo »), which is not the row's (« Silo (2023) »).
  it("stops the follow it says it stops, and keeps the one it says it keeps", async () => {
    followed = ["Silo"];
    await openDeleteDialog(rows("Silo (2023)"));
    const [stop, keep] = opened[0].actions.filter((action) => action.run);
    expect(stop.text).toBe(i18next.t("verbs.library.delete.deleteAndStop"));
    await stop.run?.();
    expect(stopped).toEqual(["Silo"]);
    expect(removed).toEqual([["Silo (2023)"]]);

    stopped.length = 0;
    await keep.run?.();
    expect(stopped).toEqual([]);
  });

  // ONE FOLLOW, SEVERAL FOLLOWERS (operator, 2026-12-30): the deletion takes the account alone off what others hold too.
  describe("a follow others hold", () => {
    const say = (key: string, values?: Record<string, unknown>) => i18next.t(`verbs.library.delete.${key}`, values ?? {});
    const acts = () => opened[0].actions.filter((action) => action.run);

    it("is left by the account alone, and says who stays", async () => {
      followed = ["Silo"];
      sharing = { Silo: { others: "Léa", mine: true } };
      await openDeleteDialog(rows("Silo"));
      expect(acts().map((action) => action.text)).toEqual([say("deleteAndLeave"), say("deleteAndKeep")]);
      expect(wordsOf(opened[0]).join(" ")).toContain(say("followedByOthers", { title: "Silo", names: "Léa" }));
      await acts()[0].run?.();
      expect(stopped).toEqual(["Silo"]);
      expect(said.at(-1)).toContain(say("followLeft"));
    });

    it("is not the account's to stop where it does not follow it", async () => {
      followed = ["Silo"];
      sharing = { Silo: { others: "Léa", mine: false } };
      await openDeleteDialog(rows("Silo"));
      expect(acts().map((action) => action.text)).toEqual([say("deleteAndKeep")]);
    });

    it("does not take the act away from what the account follows alone", async () => {
      followed = ["Silo", "Furious", "Lucky"];
      sharing = { Silo: { others: "Léa", mine: true }, Lucky: { others: "Léa", mine: false } };
      await openDeleteDialog(rows("Silo", "Furious", "Lucky"));
      expect(acts()[0].text).toBe(say("deleteAndLeave"));
      await acts()[0].run?.();
      expect(stopped).toEqual(["Silo", "Furious"]);
      expect(said.at(-1)).toContain(say("followLeftSome"));
    });

    it("is said kept by nothing where it ends for everybody with its film", async () => {
      followed = ["Heat"];
      brought = ["Heat"];
      sharing = { Heat: { others: "Léa", mine: true } };
      await openDeleteDialog(rows("Heat (1995)"));
      expect(acts().map((action) => action.text)).toEqual([say("deleteAndStop")]);
      await acts()[0].run?.();
      expect(stopped).toEqual([]);
      expect(said.at(-1)).toContain(say("followStopped"));
    });
  });

  // The rehearsal's screen reading (finding 4): « re-téléchargés à la prochaine recherche » beside
  // « Recherche automatique : arrêtée ».
  it("promises no next search to a followed title once the scheduler says none is scheduled", async () => {
    followed = ["Silo"];
    for (const [answer, expected, refused] of [
      [true, "followedText", "followedTextStopped"],
      [undefined, "followedText", "followedTextStopped"],
      [false, "followedTextStopped", "followedText"],
    ] as const) {
      opened.length = 0;
      scheduled = answer;
      await openDeleteDialog(rows("Silo"));
      const words = wordsOf(opened[0]);
      expect(words, String(answer)).toContain(i18next.t(`verbs.library.delete.${expected}`));
      expect(words, String(answer)).not.toContain(i18next.t(`verbs.library.delete.${refused}`));
    }
  });

  // A film the application filed is not asked again once deleted: its follow ends (`test_film_ending.py`).
  it("promises no return of a film filed since it was asked, and offers to keep no follow that ends", async () => {
    followed = ["Heat"];
    brought = ["Heat"];
    for (const search of [true, false]) {
      opened.length = 0;
      scheduled = search;
      await openDeleteDialog(rows("Heat (1995)"));
      const words = wordsOf(opened[0]);
      expect(words).toContain(i18next.t("verbs.library.delete.followedBrought", { count: 1 }));
      expect(words).not.toContain(i18next.t("verbs.library.delete.deleteAndKeep"));
      expect(words.join(" ")).not.toContain(i18next.t("verbs.library.delete.followedText"));
      expect(words.join(" ")).not.toContain(i18next.t("verbs.library.delete.followedTextStopped"));
    }
  });

  it("names the film that will not return beside the show that will", async () => {
    followed = ["Heat", "Silo"];
    brought = ["Heat"];
    await openDeleteDialog(rows("Heat (1995)", "Silo"));
    const words = wordsOf(opened[0]);
    const except = i18next.t("verbs.library.delete.followedBroughtNamed", { count: 1, titles: "Heat (1995)" });
    expect(words).toContain(`${i18next.t("verbs.library.delete.followedText")} ${except}`);
    expect(words).toContain(i18next.t("verbs.library.delete.deleteAndKeep"));
  });

  it("stops every follow of a selection, and nothing that is not followed", async () => {
    followed = ["Silo", "Furious"];
    await openDeleteDialog(rows("Silo (2023)", "Les Animaniacs", "Furious (2026)"));
    await opened[0].actions.find((action) => action.run)?.run?.();
    expect(stopped).toEqual(["Silo", "Furious"]);
  });

  it("names the title it removed", async () => {
    await openDeleteDialog(rows("Les Animaniacs"));
    await opened[0].actions.find((a) => a.run)?.run?.();
    expect(said.at(-1)).toBe(i18next.t("verbs.library.delete.done", { title: "Les Animaniacs" }));
    expect(said.at(-1)).toContain("Les Animaniacs");
  });

  // ONE MORE NAME TAKES THE ROOM OF « et 1 autre »: it is named, and from two hidden on they are a tap away
  // (replayed on dev, 2026-12-26: the fifth medium going was named nowhere).
  it("names every medium that goes, folding only from two hidden on", async () => {
    const titled = (count: number) => Array.from({ length: count }, (_, at) => row(`Medium ${at + 1}`, String(900 + at), "tmdb"));
    const list = () => {
      const [first] = opened[0].body;
      if (first.type !== "manifest") throw new Error("no list");
      return { named: first.entries.map((one) => one.text), folded: first.folded };
    };
    await openDeleteDialog(titled(5));
    expect(list().named).toHaveLength(5);
    expect(list().folded).toBeUndefined();

    opened.length = 0;
    await openDeleteDialog(titled(7));
    expect(list().named).toHaveLength(4);
    expect(list().folded?.entries.map((one) => one.text)).toEqual(["Medium 5", "Medium 6", "Medium 7"]);
    expect(list().folded?.open).toContain("3 ");
  });

  // O-5 B: an identity two library rows hold is not deleted until the duplicate
  // is settled — the dialog names it and offers nothing but to close.
  it("refuses a duplicated identity before anything is offered", async () => {
    await openDeleteDialog([DUPLICATE]);
    const descriptor = opened[0];
    expect(descriptor.heading).toBe(i18next.t("verbs.library.delete.blockedHeadingOne", { title: "Doctor Who" }));
    expect(descriptor.actions.filter((action) => action.run)).toEqual([]);
    expect(wordsOf(descriptor)).toContain(i18next.t("verbs.library.delete.heldByRows", { count: 2 }));
    expect(removed).toEqual([]);
  });

  // Row 750 (a): the count served is rows AND folders (one row over several folders, two rows of one id, a phantom),
  // so the words say a medium present several times — never « lignes », « dossiers », « doublon », nor a « réglez-le
  // d'abord » the screen offers no way to follow.
  it("says a medium present several times under one identifier, with no word the count cannot back", async () => {
    await openDeleteDialog([DUPLICATE]);
    const drawn = wordsOf(opened[0]);
    expect(drawn).toContain("présent 2 fois, un même identifiant"); // french-ok: the rendered words
    expect(drawn.join(" ")).toContain("Ce média est présent plusieurs fois dans la médiathèque sous un même identifiant"); // french-ok: the rendered words
    // WHERE IT IS SETTLED: the library's own section, which lists its folders.
    expect(drawn.join(" ")).toContain("en haut de la Médiathèque"); // french-ok: the rendered words
    for (const sentence of [drawn.join(" "), i18next.t("refusals.media.ambiguous")]) {
      expect(sentence).not.toMatch(/doublon|lignes/i); // french-ok: the words the sentences must not hold
    }
    expect(i18next.t("refusals.media.ambiguous")).toContain("présent plusieurs fois dans la médiathèque"); // french-ok: the rendered words
  });

  it("refuses a selection holding a duplicate, naming only what cannot go", async () => {
    await openDeleteDialog([row("Les Animaniacs"), DUPLICATE, row("Silo")]);
    const entries = opened[0].body.flatMap((block) => (block.type === "manifest" ? block.entries.map((e) => e.text) : []));
    expect(entries).toEqual(["Doctor Who"]);
    expect(opened[0].actions.filter((action) => action.run)).toEqual([]);
  });

  // Every library entry is identified (the operator, 2026-10-03): an identity
  // the library no longer holds is said as the layer refuses it.
  it("says a medium the library no longer holds is unknown, and offers nothing", async () => {
    await openDeleteDialog([row("Gone Title", "gone")]);
    expect(opened).toEqual([]);
    expect(said).toEqual([i18next.t("refusals.media.not_found")]);
    expect(removed).toEqual([]);
  });

  // TWO MEDIA, ONE TITLE: « RoboCop » 1987 (TMDB 5548) and 2014 (TMDB 97020).
  // Each id is held by one row, so nothing is ambiguous — and the removal of
  // the 2014 row names TMDB 97020, never the medium the title found first.
  it("deletes the one of two media sharing a title that its row names", async () => {
    await openDeleteDialog([row("RoboCop", "97020", "tmdb")]);
    expect(opened[0].actions.filter((action) => action.run)).toHaveLength(1);
    await opened[0].actions.find((action) => action.run)?.run?.();
    expect(removedRefs).toEqual([["tmdb:97020"]]);
  });

  it("deletes both of two media sharing a title when both rows are ticked, each by its own id", async () => {
    await openDeleteDialog([row("RoboCop", "5548", "tmdb"), row("RoboCop", "97020", "tmdb")]);
    expect(opened[0].heading).toBe(i18next.t("verbs.library.delete.headingMany", { media: 2 }));
    await opened[0].actions.find((action) => action.run)?.run?.();
    expect(removedRefs).toEqual([["tmdb:5548", "tmdb:97020"]]);
  });

  // R2 (« Raison par médias », 2026-10-05): the layer answers each medium, and
  // a kept one is named with its reason — never said deleted.
  describe("a medium the layer keeps", () => {
    /** Confirms the dialog the doomed media open; answers the dialog drawn after it. */
    async function confirm(doomed: ReturnType<typeof row>[]): Promise<DialogDescriptor | undefined> {
      await openDeleteDialog(doomed);
      await opened[0].actions.find((action) => action.run)?.run?.();
      return opened[1];
    }

    /** What the kept dialog says each medium did, title by title: a line each, the title in bold, then its reason. */
    function reasons(descriptor: DialogDescriptor | undefined): Record<string, string> {
      const lines = (descriptor?.body ?? []).flatMap((block) =>
        block.type === "paragraph" && block.runs[0]?.strong ? [block.runs] : [],
      );
      for (const runs of lines) expect(runs[1]?.text).toBe(i18next.t("verbs.library.delete.keptSeparator"));
      return Object.fromEntries(lines.map((runs) => [runs[0].text, runs[2]?.text ?? ""]));
    }

    it("is named with the date its seeding is owed until, and is never said deleted", async () => {
      freezeClock("2026-10-01");
      const owedUntil = Date.UTC(2026, 9, 12, 12, 0) / 1000;
      kept = { "tvdb:id-Silo": { reason: "seed_owed", owedUntil } };
      const after = await confirm(rows("Silo"));
      expect(after?.heading).toBe(i18next.t("verbs.library.delete.keptHeadingOne", { title: "Silo" }));
      expect(reasons(after).Silo).toBe(
        i18next.t("verbs.library.delete.keptSeedOwed", { day: "12 octobre", time: timeOfDay(owedUntil) }),
      );
      expect(said.filter((message) => message.includes(i18next.t("verbs.library.delete.done", { title: "Silo" })))).toEqual([]);
    });

    it("says a date already passed is reached and checked at the next reading", async () => {
      freezeClock("2026-10-13");
      kept = { "tvdb:id-Silo": { reason: "seed_owed", owedUntil: Date.UTC(2026, 9, 12, 12, 0) / 1000 } };
      const said = reasons(await confirm(rows("Silo"))).Silo;
      expect(said).toContain("échéance atteinte, vérification au prochain relevé"); // french-ok: the operator's words
      expect(said).not.toContain("12 octobre"); // french-ok: the past date
    });

    // SENTENCES FOLLOW THESE ON THE SAME LINE: « … à 15 h 20 Rien n'en serait supprimé. » lacked its full stop.
    it("ends every reason with a full stop", () => {
      for (const key of ["keptSeedOwed", "keptSeedReached", "keptSeedOwedUndated", "keptRulesUnwritten",
        "keptSeedStateUnrecorded", "keptSeedFilingUnknown", "keptDiskUnreachable", "keptFailed", "keptOutsideSandbox"])
        expect(i18next.t(`verbs.library.delete.${key}`), key).toMatch(/\.$/);
    });

    it("says the seeding is owed without a date when the store does not know it", async () => {
      kept = { "tvdb:id-Silo": { reason: "seed_owed", owedUntil: null } };
      expect(reasons(await confirm(rows("Silo"))).Silo).toBe(i18next.t("verbs.library.delete.keptSeedOwedUndated"));
    });

    it("reads a medium kept because its tracker's seeding rules are not written as a refusal, never a deletion", async () => {
      // Row 832's reason, worded by row 862: its own sentence naming the tracker, never the undated seed owed of a
      // tracker whose rules are known, never a failure nor a success.
      kept = { "tvdb:id-Silo": { reason: "seed_rules_unwritten", owedUntil: null, tracker: "rivertrack" } };
      const after = await confirm(rows("Silo"));
      expect(after?.heading).toBe(i18next.t("verbs.library.delete.keptHeadingOne", { title: "Silo" }));
      expect(reasons(after).Silo).toBe(i18next.t("verbs.library.delete.keptRulesUnwritten", { tracker: "rivertrack" }));
      expect(reasons(after).Silo).toContain("rivertrack");
      expect(reasons(after).Silo).not.toBe(i18next.t("verbs.library.delete.keptSeedOwedUndated"));
      expect(said.filter((message) => message.includes(i18next.t("verbs.library.delete.done", { title: "Silo" })))).toEqual([]);
    });

    it("says « its tracker » when the server names no tracker for the unwritten rules", async () => {
      kept = { "tvdb:id-Silo": { reason: "seed_rules_unwritten", owedUntil: null, tracker: null } };
      const unnamed = reasons(await confirm(rows("Silo"))).Silo;
      expect(unnamed).toBe(i18next.t("verbs.library.delete.keptRulesUnwritten", {
        tracker: i18next.t("verbs.library.delete.keptRulesTrackerUnnamed"),
      }));
      expect(unnamed).not.toContain("undefined");
    });

    it("says a medium whose seeding state is recorded nowhere is kept for it, never owed nor deleted", async () => {
      // Row 873: a torrent filed in it has no obligation row; the pass reads it again.
      kept = { "tvdb:id-Silo": { reason: "seed_state_unrecorded", owedUntil: null } };
      const after = await confirm(rows("Silo"));
      expect(after?.heading).toBe(i18next.t("verbs.library.delete.keptHeadingOne", { title: "Silo" }));
      expect(reasons(after).Silo).toBe(i18next.t("verbs.library.delete.keptSeedStateUnrecorded"));
      expect(said.filter((message) => message.includes(i18next.t("verbs.library.delete.done", { title: "Silo" })))).toEqual([]);
    });

    it("says a medium that may hold the files of a torrent still owed is kept for it, never owed nor deleted", async () => {
      // Its filing was recorded nowhere: a debt that may be this folder's is not said to be.
      kept = { "tvdb:id-Silo": { reason: "seed_filing_unknown", owedUntil: null } };
      const after = await confirm(rows("Silo"));
      expect(after?.heading).toBe(i18next.t("verbs.library.delete.keptHeadingOne", { title: "Silo" }));
      expect(reasons(after).Silo).toBe(i18next.t("verbs.library.delete.keptSeedFilingUnknown"));
      expect(said.filter((message) => message.includes(i18next.t("verbs.library.delete.done", { title: "Silo" })))).toEqual([]);
    });

    it("says its disk is unplugged", async () => {
      kept = { "tvdb:id-Silo": { reason: "disk_unreachable", owedUntil: null } };
      expect(reasons(await confirm(rows("Silo"))).Silo).toBe(i18next.t("verbs.library.delete.keptDiskUnreachable"));
    });

    it("says a folder would not go", async () => {
      kept = { "tvdb:id-Silo": { reason: "failed", owedUntil: null } };
      expect(reasons(await confirm(rows("Silo"))).Silo).toBe(i18next.t("verbs.library.delete.keptFailed"));
    });

    // ROW 718: a sandbox's guard refused one of its folders — its own words, never « a folder would not go ».
    it("says the medium lies outside this environment's folders", async () => {
      kept = { "tmdb:9101": { reason: "outside_sandbox", owedUntil: null } };
      const said = reasons(await confirm([row("Invented Film (2031)", "9101", "tmdb")]));
      expect(said["Invented Film (2031)"]).toBe(i18next.t("verbs.library.delete.keptOutsideSandbox"));
      expect(said["Invented Film (2031)"]).not.toBe(i18next.t("verbs.library.delete.keptFailed"));
    });

    it("counts what went against what was asked, and names only what stayed", async () => {
      kept = { "tvdb:id-Earl": { reason: "disk_unreachable", owedUntil: null } };
      const after = await confirm(rows("Les Animaniacs", "Earl", "Silo"));
      expect(after?.heading).toBe(i18next.t("verbs.library.delete.partlyHeading", { deleted: 2, asked: 3 }));
      expect(Object.keys(reasons(after))).toEqual(["Earl"]);
      expect(after?.actions.filter((action) => action.run)).toEqual([]);
    });

    it("keeps the follow of a medium that stayed, and stops the one of a medium that went", async () => {
      followed = ["Silo", "Furious"];
      kept = { "tvdb:id-Furious": { reason: "seed_owed", owedUntil: null } };
      await openDeleteDialog(rows("Silo (2023)", "Furious (2026)"));
      await opened[0].actions.find((action) => action.run)?.run?.();
      expect(stopped).toEqual(["Silo"]);
    });

    it("says a request the network held has not gone yet", async () => {
      held = true;
      await confirm(rows("Silo"));
      expect(said).toEqual([i18next.t("verbs.library.deleteHeld")]);
      expect(opened).toHaveLength(1);
    });
  });
});
