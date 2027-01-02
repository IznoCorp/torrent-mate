// An act that waits its turn: what is said of it, when its end is said, and how it is taken back.
//
// WHAT MAKES THIS NON-VACUOUS. The ends are compared between two reads, as the watch does, and each sentence is read in
// the interface's own words: an act done before this page asked it, one ended twice, one another account asked and one
// taken back are all there to be said wrongly.
import { QueryClient } from "@tanstack/react-query";
import i18next from "i18next";
import { beforeEach, describe, expect, it, vi } from "vitest";
import "../i18n";
import { askedOutcomes, claimAsked, forgetAskedOutcomes, keepAsked, takeAsked } from "./asked-outcomes";
import { endWords, endedSince, installQueuedActVerbs, lineWords, queuedActsQuery, sayEnds, sayQueued, type QueuedAct } from "./queued-acts";
import { showsAct } from "../ui/queued-acts";

const seen = vi.hoisted(() => ({ toasts: [] as string[], sent: [] as string[], fails: null as unknown, verbs: new Map<string, (value: string, element: unknown) => unknown>() }));

vi.mock("./shell-doors", () => ({ toast: { show: ({ message }: { message: string }) => seen.toasts.push(message) } }));
vi.mock("./verbs", () => ({ registerVerb: (name: string, act: (value: string, element: unknown) => unknown) => seen.verbs.set(name, act) }));
vi.mock("./query-client", async (original) => ({
  ...(await original<object>()),
  send: async (method: string, path: string) => {
    seen.sent.push(`${method} ${path}`);
    if (seen.fails !== null) throw seen.fails;
    return { ok: true };
  },
}));

const ACT: QueuedAct = {
  uid: "a1", verb: "delete_library", title: "Voyage", state: "queued", askedAt: 1, settledAt: null, waitReason: "behind_run",
  outcome: null, reason: null, correctionBlock: null, owedUntil: null, tracker: null, foldersDeleted: 0, foldersPartlyDeleted: 0, videosLeft: null, videosBefore: null, foldersLeft: [], folderKept: null, filedAgain: false, plexFollows: false, ref: { provider: "tmdb", providerId: "7" },
  folder: null, entry: null, mediaId: null, journeyId: null, decisionId: null, cancellable: true, mine: true,
};
const ended = (more: Partial<QueuedAct> = {}): QueuedAct => ({ ...ACT, state: "settled", settledAt: 2, outcome: "done", cancellable: false, ...more });
const CUT = { outcome: "interrupted", reason: "library.deletion_cut_short" } as const;
const say = (key: string, options?: Record<string, string>) => i18next.t(`acts.${key}`, options);

beforeEach(async () => {
  forgetAskedOutcomes();
  Object.assign(seen, { toasts: [], sent: [], fails: null });
  await i18next.changeLanguage("fr");
});

describe("the end of an act", () => {
  it("is said for one seen waiting, once, and not for one that had ended before", () => {
    expect(endedSince(undefined, [ended()])).toEqual([]);
    expect(endedSince([ACT], [ended()])).toEqual([ended()]);
    expect(endedSince([ended()], [ended()])).toEqual([]);
  });

  it.each([
    ["reclassify_staged", "sorted"], ["restore_reclassified", "restored"], ["enqueue_staged", "sorted"], ["return_quarantined", "quarantine"],
  ] as const)("says %s refused for what is gone was already done", (verb, place) => {
    const said = endWords(ended({ verb, outcome: "refused", reason: "media.not_found" }));
    expect(said).toContain(say(`alreadyDone.${place}`));
    expect(said).not.toContain(i18next.t("refusals.media.not_found"));
  });

  it("is said for one just asked that ended before it was ever read waiting", () => {
    sayQueued("delete_library", "Voyage", "a2");
    expect(seen.toasts).toEqual([say("taken", { what: say("what.delete_library"), title: "Voyage" })]);
    expect(endedSince([], [ended({ uid: "a2" })])).toEqual([ended({ uid: "a2" })]);
    expect(endedSince([], [ended({ uid: "a2" })])).toEqual([]);
  });

  // A DELETION QUEUED, the page loaded again, and its end said nowhere where it came meanwhile.
  it("is said once for one asked before the page was loaded, that ended meanwhile", () => {
    keepAsked("a3", { kind: "act", title: "" });
    const [done] = endedSince(undefined, [ended({ uid: "a3" })]);
    sayEnds([done]);
    expect(seen.toasts).toEqual([say("end.delete_library", { title: "Voyage" })]);
    expect(askedOutcomes()).toEqual({});
  });

  it("is not said again by a tab whose neighbour said it", () => {
    keepAsked("a4", { kind: "act", title: "" });
    vi.stubGlobal("document", { visibilityState: "hidden", addEventListener: (_: string, seenAgain: () => void) => {
      forgetAskedOutcomes();
      vi.unstubAllGlobals();
      seenAgain();
    }, removeEventListener: () => undefined });
    sayEnds([ended({ uid: "a4" })]);
    expect(seen.toasts).toEqual([]);
  });

  // TWO TABS OPEN: the second learned of the end once the first had said it, and took it for one asked elsewhere.
  it("is not said by a tab that learns of it after its neighbour said it", () => {
    keepAsked("a5", { kind: "act", title: "" });
    expect(takeAsked("a5")).toBe(true);
    sayEnds([ended({ uid: "a5" })]);
    expect(seen.toasts).toEqual([]);
  });

  it("is said by the one tab the browser gives it to, both learning of it at once", async () => {
    keepAsked("a6", { kind: "act", title: "" });
    const free = [{}, null];
    vi.stubGlobal("navigator", { locks: {
      request: async (_: string, __: object, held: (lock: object | null) => unknown) => void held(free.shift() ?? null),
    } });
    sayEnds([ended({ uid: "a6" })]);
    await vi.waitFor(() => expect(seen.toasts).toHaveLength(1));
    // The other tab still reads it owed: what the first wrote has not reached it.
    keepAsked("a6", { kind: "act", title: "" });
    const neighbour = await claimAsked(["a6"], (taken) => taken.join());
    vi.unstubAllGlobals();
    expect(neighbour).toBe("");
  });

  // A DELETION DONE AT ONCE said « supprimé » twice (dev, 2026-12-29): the event of its end beat the answer that names it.
  it("is said once, and never as waiting, where it came before the answer that names the act", () => {
    const [done] = endedSince([{ ...ACT, uid: "a7" }], [ended({ uid: "a7" })]);
    sayEnds([done]);
    sayQueued("delete_library", "Voyage", "a7");
    expect(seen.toasts).toEqual([say("end.delete_library", { title: "Voyage" })]);
    // THE PAGE LOADED AGAIN, or another tab, finds nothing owed.
    expect(askedOutcomes()).toEqual({});
  });

  it("is said to who asked it alone", () => {
    sayEnds([ended({ mine: false })]);
    expect(seen.toasts).toEqual([]);
    sayEnds([ended(), ended({ title: "Autre" })]);
    expect(seen.toasts).toEqual([`${say("end.delete_library", { title: "Voyage" })} ${say("end.delete_library", { title: "Autre" })}`]);
  });

  it.each([
    ["nothing left", ended({ reason: "media.not_found" }), () => say("end.nothingLeft", { title: "Voyage" })],
    ["gone from the staging, maybe filed", ended({ verb: "discard_staged", reason: "media.not_found" }),
      () => say("end.nothingLeftStaged", { title: "Voyage" })],
    ["changed since", ended({ outcome: "refused", reason: "library.folders_changed" }),
      () => say("end.refused", { title: "Voyage", reason: say("end.changed") })],
    ["a correction refused, with its reason",
      ended({ verb: "undo_correction", outcome: "refused", reason: "library.correction_refused", correctionBlock: "name_taken" }),
      () => say("end.refused", { title: "Voyage", reason: i18next.t("screens.maintenance.offCatalogue.block.name_taken") })],
    ["a kept folder whose video is not sound, said once that nothing went",
      ended({ verb: "keep_folder", outcome: "refused", reason: "library.kept_video_unsound" }),
      () => say("end.refusedSaid", { title: "Voyage", reason: "Dans le dossier à garder, une vidéo est abîmée, illisible ou a changé depuis son analyse\u00a0: rien n'a été supprimé." })],
    ["a file that waits no more, said once that nothing changed",
      ended({ verb: "correct_episode", outcome: "refused", reason: "library.file_not_waiting" }),
      () => say("end.refusedSaid", { title: "Voyage", reason: i18next.t("refusals.library.file_not_waiting") })],
    ["an undo whose correction is gone, said once that nothing changed",
      ended({ verb: "undo_correction", outcome: "refused", reason: "library.correction_gone" }),
      () => say("end.refusedSaid", { title: "Voyage", reason: i18next.t("refusals.library.correction_gone") })],
    ["a code no words know", ended({ outcome: "refused", reason: "no.such" }),
      () => say("end.refused", { title: "Voyage", reason: say("end.refusedPlain") })],
    ["interrupted", ended({ outcome: "interrupted" }), () => say("end.interrupted", { title: "Voyage" })],
    ["a deletion whose end is not proved",
      ended({ outcome: "interrupted", reason: "library.deletion_unproven" }), () => say("end.unproven", { title: "Voyage" })],
    ["a deletion cut short, with what remains and how to finish it",
      ended({ outcome: "interrupted", reason: "library.deletion_cut_short", videosLeft: 5, videosBefore: 8 }),
      () => i18next.t("acts.end.cutShort.delete_library", { title: "Voyage", count: 5, before: 8 })],
    // « Supprimez ce média » WOULD DELETE THE FOLDER KEPT: the other folders' act has its own words.
    ["the other folders' deletion cut short, the folder kept named",
      ended({ ...CUT, verb: "keep_folder", videosLeft: 1, videosBefore: 1, folderKept: "Disk1:films/Voyage" }),
      () => i18next.t("acts.end.cutShort.keep_folder", {
        title: "Voyage", count: 1, before: 1, folder: "Disk1 · films/Voyage", button: i18next.t("screens.library.sameId.keep"),
      })],
    ["a deletion cut short, a folder of it left to look at by hand",
      ended({ ...CUT, videosLeft: 0, videosBefore: 1, foldersLeft: ["Disk1:films/Voyage"] }),
      () => `${say("end.cutShort.noVideo", { title: "Voyage" })} ${i18next.t("acts.end.cutShort.folders", { count: 1, folders: "Disk1 · films/Voyage" })}`],
    // DELETED AGAIN, THE NEW FILES WOULD GO TOO: the former videos are said, and nothing is advised but a look.
    ["a deletion cut short, files having come since",
      ended({ ...CUT, videosLeft: 2, videosBefore: 4, filedAgain: true }),
      () => i18next.t("acts.end.cutShort.filedAgain", { title: "Voyage", count: 2, before: 4 })],
    ["kept", ended({ outcome: "kept", reason: "disk_unreachable" }),
      () => say("end.kept", { title: "Voyage", reason: i18next.t("verbs.library.delete.keptDiskUnreachable") })],
    ["kept with a folder half gone", ended({ outcome: "kept", reason: "failed", foldersPartlyDeleted: 1 }),
      () => `${say("end.kept", { title: "Voyage", reason: i18next.t("verbs.library.delete.keptFailed") })} ${i18next.t("screens.library.sameId.keptPartly")}`],
  ])("has its own words: %s", (_, act, words) => {
    expect(endWords(act)).toBe(words());
  });

  it("never tells to delete a medium the reader keeps, in either language", async () => {
    for (const [language, advice] of [["fr", "Supprimez ce média"], ["en", "Delete this medium"]] as const) { // french-ok: the catalogue's own words
      await i18next.changeLanguage(language);
      const cut = { ...CUT, videosLeft: 2, videosBefore: 4, folderKept: "Disk1:films/Voyage" };
      expect(endWords(ended(cut))).toContain(advice);
      expect(endWords(ended({ ...cut, verb: "keep_folder" }))).not.toContain(advice);
      expect(endWords(ended({ ...cut, filedAgain: true }))).not.toContain(advice);
    }
  });

  it.each(["delete_library", "keep_folder", "discard_staged", "delete_staged", "enqueue_staged", "abandon_journey", "correct_episode", "undo_correction", "delete_quarantined", "return_quarantined",
    "reclassify_staged", "restore_reclassified", "confirm_plex", "correct_plex"] as const)(
    "has a sentence for %s in both languages", async (verb) => {
      for (const language of ["fr", "en"]) {
        await i18next.changeLanguage(language);
        expect(endWords(ended({ verb }))).toContain("Voyage");
        expect(lineWords({ ...ACT, verb })).not.toContain("acts.");
      }
    });
});

describe("an answer to a Plex match that waited", () => {
  beforeEach(async () => { await i18next.changeLanguage("fr"); });

  it("says the check ended by itself, with nothing left to answer", () => {
    expect(endWords(ended({ verb: "confirm_plex", reason: "journey.ended" }))).toBe(i18next.t("acts.end.nothingLeftPlex", { title: "Voyage" }));
  });

  it("says why a confirmation was not made on another match", () => {
    expect(endWords(ended({ verb: "confirm_plex", outcome: "refused", reason: "journey.plex_match_changed" })))
      .toContain(i18next.t("refusals.journey.plex_match_changed"));
  });
});

describe("where an act is shown", () => {
  const recent = ended({ outcome: "refused", reason: "media.ambiguous", settledAt: Date.now() / 1000 - 60 });

  it("is where it was asked, and on its own medium's sheet", () => {
    expect(showsAct(ACT, { verbs: ["delete_library"] })).toBe(true);
    expect(showsAct(ACT, { verbs: ["discard_staged"] })).toBe(false);
    expect(showsAct(ACT, { of: { tmdb: 7 } })).toBe(true);
    expect(showsAct(ACT, { of: { tmdb: 8, tvdb: 7 } })).toBe(false);
  });

  it("keeps a deletion cut short beside « Supprimer » for as long as it is listed, where another end leaves after an hour", () => {
    const old = { outcome: "interrupted" as const, settledAt: Date.now() / 1000 - 5 * 3600 };
    expect(showsAct(ended(old), { of: { tmdb: 7 } })).toBe(false);
    expect(showsAct(ended({ ...old, reason: "library.deletion_cut_short", videosLeft: 2, videosBefore: 4 }), { of: { tmdb: 7 } })).toBe(true);
  });

  // « Friends (1994) · Gardé » stood in the quarantine 26 minutes after its entry was deleted (dev, 2026-12-29).
  it("lets the end of an act go with the entry it was about, and with it alone", () => {
    const kept = ended({ verb: "return_quarantined", outcome: "kept", reason: "names_another", settledAt: Date.now() / 1000, entry: "e1" });
    expect(showsAct(kept, { entries: ["e1"] })).toBe(true);
    expect(showsAct(kept, { entries: ["e2"] })).toBe(false);
    expect(showsAct({ ...kept, entry: null }, { entries: [] })).toBe(true);
    // SYSTÈME KEEPS THE DAY'S ENDS, whatever became of the entry.
    expect(showsAct(kept, { ended: "day" })).toBe(true);
  });

  it("keeps there the ends that need a look for an hour, and every end in the System page", () => {
    expect(showsAct(recent, {})).toBe(true);
    expect(showsAct({ ...recent, settledAt: Date.now() / 1000 - 7200 }, {})).toBe(false);
    expect(showsAct({ ...recent, outcome: "done" }, {})).toBe(false);
    expect(showsAct(ended(), { ended: "day" })).toBe(true);
  });
});

describe("taking an act back", () => {
  /** Taps « Annuler » on the act. */
  async function cancel(): Promise<QueryClient> {
    const client = new QueryClient();
    client.setQueryData(queuedActsQuery.queryKey, { acts: [ACT] });
    installQueuedActVerbs(client);
    await seen.verbs.get("queued-act-cancel")?.("a1", null);
    return client;
  }

  it("removes it from the list and says that nothing was done", async () => {
    const client = await cancel();
    expect(seen.sent).toEqual(["DELETE /api/v1/acts/a1"]);
    expect(client.getQueryData(queuedActsQuery.queryKey)).toEqual({ acts: [] });
    expect(seen.toasts).toEqual([say("cancelled", { title: "Voyage" })]);
  });

  it("says that it is too late when it has started, and keeps it listed", async () => {
    seen.fails = { status: 409, code: "act.started" };
    const client = await cancel();
    expect(client.getQueryData(queuedActsQuery.queryKey)).toEqual({ acts: [ACT] });
    expect(seen.toasts).toEqual([i18next.t("refusals.act.started")]);
  });
});
