// Système's lines are composed HERE, from the facts the server answers (K8-G1, G2, G8, G9, G10).
//
// WHAT MAKES THIS NON-VACUOUS. Every expectation is a whole sentence of the committed
// French resource, rebuilt from the fact's own figures: a composition that dropped a
// figure, printed a code or kept a sentence the wire used to carry fails by the string.
import { describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import { momentOf } from "../../lib/clock";
import type { Schemas } from "../../lib/contract-schemas";
import DISKS from "../../mocks/seeds/disks.json";
import RUNS from "../../mocks/seeds/pipeline-runs.json";
import { systemLiveRules } from "./live";
import { passageOutcome } from "./outcome";
import { commandName } from "../../lib/command-name";
import {
  dependencyRow,
  dependencyRows,
  diskRow,
  errorRows,
  indexRow,
  lockHolderLine,
  orphanKind,
  schedulerRow,
  serviceRow,
  sourceRow,
} from "./compose";
import { reasonInWords } from "../../lib/reasons";
import { runLabel, whatItDid, whatRan } from "./run-list";

await i18next.changeLanguage("fr");

const SINCE = Date.parse("2026-08-10T07:36:00Z") / 1000;
const say = i18next.t.bind(i18next) as unknown as Parameters<typeof whatItDid>[1];
const AGO_3_DAYS = 3 * 86400 + 60;
/** The unit the two floor settings are read in by the engine: a binary gigabyte. */
const GIB = 1024 ** 3;
/** A figure's narrow spaces, flattened to the plain one an expectation is written with. */
const flat = (text: string | undefined) => (text ?? "").replace(/\s/g, " ");

describe("a service and a dependency", () => {
  it("names the component, says its state in one word and since when", () => {
    expect(serviceRow({ id: "supervisor", state: "reachable", since: SINCE, checkedAt: SINCE })).toEqual({
      label: "Moteur", value: "joignable", tone: "success", // french-ok: the rendered words
      secondaryLine: `depuis ${momentOf(SINCE)}`, // french-ok: the rendered words
    });
  });

  it("says since when it does not answer", () => {
    const row = dependencyRow({ id: "plex", state: "offline", since: SINCE, checkedAt: SINCE });
    expect(row).toMatchObject({ label: "Plex", value: "hors ligne", tone: "alert" }); // french-ok: the rendered words
    expect(row.secondaryLine).toBe(`ne répond pas depuis ${momentOf(SINCE)}`); // french-ok: the rendered words
  });

  it("says a provider that refuses its key refuses it, never that it does not answer ([947])", () => {
    const row = dependencyRow({ id: "tvdb", state: "offline", since: SINCE, checkedAt: SINCE, keyRefused: true });
    expect(row).toMatchObject({ label: "TVDB", value: "refuse notre clé", tone: "alert" }); // french-ok: the rendered words
    expect(row.secondaryLine).toBe(`depuis ${momentOf(SINCE)} — la clé est à remplacer`); // french-ok: the rendered words
    expect(row.secondaryLine).not.toContain("ne répond pas"); // french-ok: the rendered words
  });

  it("says « connexion uniquement » for a Plex that serves the sign-in alone, never a state", () => {
    const row = dependencyRow({ id: "plex", state: "unknown", since: null, checkedAt: null, restriction: "sign_in_only" });
    expect(row).toEqual({ label: "Plex", value: "connexion uniquement", tone: "neutral" }); // french-ok: the rendered words
    // The same fact in English: the word is the interface's, in both resources.
    expect(i18next.t("screens.system.signInOnly", { lng: "en" })).toBe("sign-in only");
  });

  it("says « désactivé » for a torrent client the configuration switched off, never « inconnu »", () => {
    const row = dependencyRow({ id: "qbittorrent", state: "unknown", since: null, checkedAt: null, restriction: "disabled" });
    expect(row).toEqual({ label: "qBittorrent", value: "désactivé", tone: "neutral" }); // french-ok: the rendered words
    expect(i18next.t("screens.system.disabled", { lng: "en" })).toBe("disabled");
  });

  it("still says « inconnu » for a client that is on and says nothing", () => {
    const row = dependencyRow({ id: "qbittorrent", state: "unknown", since: null, checkedAt: null });
    expect(row).toMatchObject({ label: "qBittorrent", value: "inconnu" }); // french-ok: the rendered words
  });

  it("says which category's folder no Plex section covers, beside a Plex that answers", () => {
    const plex = { id: "plex", state: "reachable", since: SINCE, checkedAt: SINCE } as const;
    const [own, uncovered] = dependencyRows({
      ...plex, withoutSection: [{ category: "tv_programs", folder: "/disk/emissions" }, { category: "anime", folder: "/disk/animes" }],
    });
    expect(own).toEqual(dependencyRow(plex));
    expect(uncovered).toMatchObject({ value: "2 dossiers", tone: "warning" }); // french-ok: the rendered words
    expect(uncovered!.secondaryLine).toContain("Émissions (/disk/emissions) · Séries d'animation (/disk/animes)."); // french-ok: the rendered words
    expect(dependencyRows(plex)).toEqual([own]);
  });

  it("keeps the state of a dependency with no restriction", () => {
    expect(dependencyRow({ id: "plex", state: "reachable", since: SINCE, checkedAt: SINCE })).toMatchObject(
      { value: "joignable", tone: "success" }, // french-ok: the rendered words
    );
  });

  it("never calls what was not looked at « joignable »", () => {
    const row = serviceRow({ id: "web", state: "unknown", since: null, checkedAt: SINCE });
    expect(row).toMatchObject({ value: "inconnu", tone: "neutral" }); // french-ok: the rendered words
    expect(row.secondaryLine).toBe(`dernière vérification : ${momentOf(SINCE)}`); // french-ok: the rendered words
  });
});

describe("a disk", () => {
  it("says a library disk's free space of its size, against the library disks' floor (row 905)", () => {
    const row = diskRow({ id: "Disk2", state: "nearly_full", freeBytes: 335e9, totalBytes: 4.1e12, floorBytes: 400 * GIB });
    expect(row).toMatchObject({ label: "Disk2", value: "bientôt plein", tone: "warning" }); // french-ok: the rendered words
    expect(flat(row.secondaryLine)).toBe("312 Gio libres sur 3,7 Tio · seuil 400 Gio"); // french-ok: the rendered line
  });

  it("says the staging's own floor, not the library disks' (row 905)", () => {
    const row = diskRow({ id: "staging", state: "room", freeBytes: 34e9, totalBytes: 1e12, floorBytes: 20 * GIB });
    expect(row.value).toBe("de la place"); // french-ok: the rendered words
    expect(flat(row.secondaryLine)).toBe("31,7 Gio libres sur 931 Gio · seuil 20 Gio"); // french-ok: the rendered line
  });

  it("says the free space and the floor alone when the size is not served", () => {
    const row = diskRow({ id: "Disk1", state: "room", freeBytes: 34e9, totalBytes: null, floorBytes: 20 * GIB });
    expect(flat(row.secondaryLine)).toBe("31,7 Gio libres · seuil 20 Gio"); // french-ok: the rendered line
  });

  it("prints the floor as the person set it, never the engine's unit rewritten (« seuil 107 Go » for 100)", () => {
    const set = (gigabytes: number) =>
      flat(diskRow({ id: "Disk1", state: "room", freeBytes: 500e9, totalBytes: null, floorBytes: Math.round(gigabytes * GIB) }).secondaryLine);
    expect(set(100)).toBe("466 Gio libres · seuil 100 Gio"); // french-ok: the rendered line
    expect(set(20)).toBe("466 Gio libres · seuil 20 Gio"); // french-ok: the rendered line
    expect(set(2.5)).toBe("466 Gio libres · seuil 2,5 Gio"); // french-ok: the rendered line
  });

  it("writes the free space in the floor's unit: under the floor, it reads under it", () => {
    // 21 decimal gigabytes are under a floor of 20 binary ones: « 21 Go libres · seuil 20 Go » read above it.
    const row = diskRow({ id: "Disk1", state: "nearly_full", freeBytes: 21e9, totalBytes: null, floorBytes: 20 * GIB });
    expect(flat(row.secondaryLine)).toBe("19,6 Gio libres · seuil 20 Gio"); // french-ok: the rendered line
  });

  it("says a volume that is not mounted, and invents no figure for it", () => {
    const row = diskRow({ id: "downloads", state: "offline", freeBytes: null, totalBytes: null, floorBytes: 400e9 });
    expect(row.label).toBe("Téléchargements de qBittorrent"); // french-ok: the rendered words
    expect(row.secondaryLine).toBe("le volume n'est pas monté"); // french-ok: the rendered words
  });
});

describe("the index's figures", () => {
  const fact = (extra: Partial<Schemas["IndexFact"]>): Schemas["IndexFact"] => (
    { id: "items", count: null, state: null, parts: null, at: null, mode: null, ...extra });

  it("draws the library's size as a quantity, in the info tone", () => {
    const row = indexRow(fact({ count: 1863, parts: { files: 97999, movies: 1018, shows: 845 } }));
    expect(row.tone).toBe("info");
    expect(flat(row.value)).toBe("1 863 titres"); // french-ok: the rendered words
    // Counted by kind over every category, and said so: the library's « Films » pill counts one category.
    expect(flat(row.secondaryLine)).toBe("97 999 fichiers · 1 018 films · 845 séries · toutes catégories"); // french-ok: the rendered line
  });

  // « Fiches à revoir : 1 invalide » led to a row that said the same words again.
  it("names the media a figure counts, the first few and how many others", () => {
    const titles = ["Alpha", "Beta"];
    const nfo = { id: "nfo", state: "to_clean", parts: { invalid: 1, missing: 1 }, titles } as const;
    expect(flat(indexRow(fact({ ...nfo, titles: [...titles], count: 2 })).secondaryLine)).toBe("1 invalide · 1 manquante — Alpha, Beta"); // french-ok: the rendered line
    expect(flat(indexRow(fact({ ...nfo, titles: [...titles], count: 3 })).secondaryLine)).toMatch(/— Alpha, Beta et 1 autre$/); // french-ok: the rendered line
    expect(flat(indexRow(fact({ id: "unidentified", state: "to_clean", count: 1200, titles: [...titles] })).secondaryLine))
      .toBe("1 200 titres — Alpha, Beta et 1 198 autres"); // french-ok: the rendered line
  });

  it("adds nothing of categories to parts that count no kind", () => {
    const nfo = indexRow(fact({ id: "nfo", count: 3, state: "to_clean", parts: { invalid: 1, missing: 2 } }));
    expect(flat(nfo.secondaryLine)).not.toContain("catégories"); // french-ok: the rendered words
  });

  it("says an anomaly by its figures, and a clean queue by its absence", () => {
    const nfo = indexRow(fact({ id: "nfo", count: 625, state: "to_clean", parts: { invalid: 18, missing: 607 } }));
    expect(nfo).toMatchObject({ value: "à nettoyer", tone: "warning" }); // french-ok: the rendered words
    expect(flat(nfo.secondaryLine)).toBe("18 invalides · 607 manquantes"); // french-ok: the rendered line
    const queue = indexRow(fact({ id: "repair_queue", count: 0, state: "none" }));
    expect(queue).toMatchObject({ value: "aucune", secondaryLine: "la file est vide" }); // french-ok: the rendered words
  });

  it("says what the last scan was, and when", () => {
    const row = indexRow(fact({ id: "last_scan", state: "succeeded", at: SINCE, mode: "full" }));
    expect(row).toMatchObject({ value: "réussi", tone: "success" }); // french-ok: the rendered words
    expect(row.secondaryLine).toBe(`balayage complet · ${momentOf(SINCE)}`); // french-ok: the rendered line
  });

  // A WALK THE BULK-CHANGE GUARD FROZE (row 804): before, the row read « échoué » and nothing said what lifts it.
  it("says a frozen walk, what its sample counted and what lifts it", () => {
    const row = indexRow(fact({
      id: "last_scan", state: "frozen", at: SINCE, mode: "quick",
      parts: { gone: 3, changed: 1, unreadable: 0, asked: 5 },
    }));
    expect(row).toMatchObject({ value: i18next.t("states.frozen"), tone: "alert" });
    expect(row.value).not.toBe(i18next.t("states.failed"));
    const said = i18next.t("screens.system.scanFrozen", { gone: 3, changed: 1, unreadable: 0, asked: 5 });
    expect(row.secondaryLine).toBe(`balayage rapide · ${momentOf(SINCE)} — ${said}`); // french-ok: the rendered line
    expect(said).toContain("--confirm-bulk-change");
    expect(said).toContain("3");
    expect(said).not.toContain("{{");
  });
});

describe("a scheduled job", () => {
  const job = (extra: Partial<Schemas["SchedulerFact"]>): Schemas["SchedulerFact"] => ({
    id: "grab", enabled: true, cron: "20 3,15 * * *", lastAt: SINCE, lastOutcome: "success",
    lastRunUid: "a", nextAt: SINCE + 3600, state: "on_time", command: "grab", offBy: null, ...extra,
  });

  it("composes its cadence and its last pass", () => {
    const row = schedulerRow(job({}));
    // french-ok: the rendered words
    expect(row).toMatchObject({ label: "Récupération des releases", value: "à l'heure", tone: "success" });
    expect(row.secondaryLine).toBe(`à 03 h 20 et 15 h 20 · dernier passage entier : ${momentOf(SINCE)}`); // french-ok: the rendered line
  });

  describe("a refresh of the suggestions", () => {
    const refresh = (extra: Partial<Schemas["SchedulerFact"]> = {}) => job({ id: "suggestions-refresh", command: "acquisition-suggestions-refresh", ...extra });
    const source = (at: number | null): Schemas["RecommendationSource"] => ({ provider: "trakt", outcome: at === null ? "never_asked" : "answered", httpStatus: null, at });
    const line = (fact: Schemas["SchedulerFact"], sources?: Schemas["RecommendationSource"][]) => schedulerRow(fact, SINCE * 1000, sources).secondaryLine;
    const NOTHING = "sans rien à demander aux sources"; // french-ok: the rendered words

    it("says that it had nothing to ask when no source was asked since it began", () => {
      expect(line(refresh(), [source(SINCE - AGO_3_DAYS), source(null)])).toContain(`${momentOf(SINCE)}, ${NOTHING}`);
    });

    it("says a whole pass when it asked one, or when nobody can tell", () => {
      // THE ASK IS STAMPED IN WHOLE SECONDS, the pass's beginning is not.
      for (const said of [line(refresh({ lastAt: SINCE + 0.7 }), [source(SINCE)]), line(refresh())]) {
        expect(said).toContain("dernier passage entier"); // french-ok: the rendered words
        expect(said).not.toContain(NOTHING);
      }
    });

    it("says it of no failed pass, nor of another job", () => {
      expect(line(refresh({ lastOutcome: "error" }), [source(null)])).not.toContain(NOTHING);
      expect(line(job({}), [source(null)])).not.toContain(NOTHING);
    });
  });

  it("says how long ago a late job last ran, and that a failed pass failed", () => {
    const now = (SINCE + AGO_3_DAYS) * 1000;
    expect(schedulerRow(job({ state: "late" }), now).secondaryLine)
      .toBe("à 03 h 20 et 15 h 20 · dernier passage entier : il y a 3 jours"); // french-ok: the rendered line
    expect(schedulerRow(job({ lastOutcome: "error" })).secondaryLine)
      .toContain("dernier passage en échec : "); // french-ok: the rendered words
    // A PASS THAT ONLY DEFERRED did not fail, and is not a whole pass either.
    expect(schedulerRow(job({ lastOutcome: "incomplete" })).secondaryLine)
      .toContain("dernier passage incomplet : "); // french-ok: the rendered words
  });

  it("says a job switched off is disabled, with the switch that did it and no hours", () => {
    const off = { enabled: false, lastAt: null, lastOutcome: null, lastRunUid: null, nextAt: null } as const;
    const own = schedulerRow(job({ ...off, offBy: "job" }));
    expect(own).toMatchObject({ value: "désactivé", tone: "neutral" }); // french-ok: the rendered words
    expect(own.secondaryLine).toBe("arrêté par la configuration · dernier passage : aucun"); // french-ok: the rendered line
    expect(schedulerRow(job({ ...off, offBy: "scheduler" })).secondaryLine)
      .toBe("tous les planificateurs sont arrêtés par la configuration · dernier passage : aucun"); // french-ok: the rendered line
    expect(own.secondaryLine).not.toContain("03 h"); // french-ok: the hours a stopped job does not promise
  });

  it("names a job by its run's name, the two index jobs adding their mode", () => {
    const named = (id: Schemas["SchedulerFact"]["id"], command: string) => schedulerRow(job({ id, command })).label;
    expect(named("backfill-ids", "library-backfill-ids")).toBe(commandName("library-backfill-ids"));
    expect(named("library-catalogue-refresh", "library-catalogue-refresh")).toBe("Rafraîchir le catalogue diffusé"); // french-ok: the rendered words
    expect(named("index-full", "library-index")).toBe("Indexer la médiathèque · analyse complète"); // french-ok: the rendered words
    expect(named("index-enrich", "library-index")).toBe("Indexer la médiathèque · enrichissement"); // french-ok: the rendered words
  });
});

describe("the errors", () => {
  it("composes the tally and the latest failure from facts", () => {
    const rows = errorRows({
      total: 14, outOf: 425,
      latest: { at: SINCE, runUid: "a", command: "grab", dryRun: false, step: "grab", code: "step_error" },
    });
    expect(rows).toHaveLength(1);
    // Preprod reading of 2026-12-26: the row read « Du code a levé — des erreurs » over refused configurations and
    // health checks. It says failed runs, whatever failed them.
    expect(rows[0]).toMatchObject({ label: "Des exécutions ont", value: "échoué", tone: "alert" }); // french-ok: the rendered words
    expect(rows[0].secondaryLine).toBe(
      `14 exécutions sur 425 en 7 jours · la dernière : début ${momentOf(SINCE)} — commande « Récupération des releases », ` // french-ok: the rendered line
      + "étape « Récupération », une étape a échoué"); // french-ok: the rendered line
  });

  // Dev, 2026-12-26: the row counted the failures and led nowhere.
  it("leads to the failed run when there is one, to their list when there are several", () => {
    const latest = { at: SINCE, runUid: "a", command: "grab", dryRun: false, step: "grab", code: "step_error" };
    expect(errorRows({ total: 1, outOf: 9, latest })[0].target).toEqual({ run: "a" });
    expect(errorRows({ total: 7, outOf: 9, latest })[0].target).toEqual({ "failed-runs": "7" });
    expect(errorRows({ total: 0, outOf: 9, latest: null })[0].target).toBeUndefined();
  });

  it("says the latest failed run was dry", () => {
    const latest = { at: SINCE, runUid: "a", command: "library-gc", dryRun: true, step: null, code: null };
    expect(errorRows({ total: 1, outOf: 9, latest })[0].secondaryLine).toContain("», à blanc"); // french-ok: the rendered line
    expect(errorRows({ total: 1, outOf: 9, latest: { ...latest, dryRun: false } })[0].secondaryLine).not.toContain("à blanc"); // french-ok: the rendered line
  });

  it("names a command recorded with its arguments", () => {
    expect(commandName("library-gc --dry-run")).toBe(commandName("library-gc"));
    expect(commandName("library-gc")).toBe(i18next.t("screens.maintenance.actions.library-gc.title"));
  });

  it("says no run failed under a label that fits the answer", () => {
    const rows = errorRows({ total: 0, outOf: 425, latest: null });
    expect(rows[0]).toMatchObject({ label: "Exécutions en échec", value: "aucune", tone: "success" }); // french-ok: the rendered words
  });

  // Journeys of 2026-12-25: a prime whose search concluded nothing was a bare « code de sortie 1 ».
  it.each([
    // french-ok: the rendered words
    ["search_inconclusive", "la recherche n'a rien pu conclure"],
    // french-ok: the rendered words
    ["follow_not_active", "le suivi n'est plus actif"],
    // french-ok: the rendered words
    ["release_gone", "la release choisie n'est plus proposée"],
    // french-ok: the rendered words
    ["release_not_taken", "la release choisie n'a pas été prise"],
    ["release_already_chosen", "une autre release avait déjà été choisie"],
  ])("words an acquisition pass's own cause (%s)", (code, words) => {
    const rows = errorRows({ total: 1, outOf: 9, latest: { at: SINCE, runUid: "a", command: "prime", dryRun: false, step: "search", code } });
    expect(rows[0].secondaryLine).toContain(words);
  });

  it("says that nothing failed when nothing did", () => {
    expect(errorRows({ total: 0, outOf: 425, latest: null })[0])
      .toMatchObject({ value: "aucune", tone: "success" }); // french-ok: the rendered words
  });
});

describe("who holds the lock", () => {
  const lock = (extra: Partial<Schemas["LockState"]>): Schemas["LockState"] => (
    { held: true, ageS: 60, stale: false, pid: null, holder: "pipeline", command: null, runUid: null, ...extra });

  it("names the holder, and the command of a maintenance run", () => {
    expect(lockHolderLine(lock({}))).toBe("tenu par un passage du pipeline"); // french-ok: the rendered words
    expect(lockHolderLine(lock({ holder: "maintenance", command: "library-clean" })))
      .toBe("tenu par la commande « Supprimer les restes des disques »"); // french-ok: the rendered words
  });

  it("says nothing of a free lock", () => {
    expect(lockHolderLine(lock({ held: false, holder: null }))).toBeUndefined();
  });
});

describe("a step's reason", () => {
  it("words the code with its facts, the checks named", () => {
    expect(reasonInWords({ code: "step.verify.blocked", params: { name: "Silo", checks: ["video_present", "nfo_valid"] } }))
      .toBe("Silo : bloqué par la vérification — points non remplis : vidéo présente, fiche complète (titre, et année pour un film)"); // french-ok: the rendered line
  });

  it("counts what was scraped", () => {
    expect(reasonInWords({ code: "step.scrape.scraped", params: { name: "Silo", nfo: 1, artwork: 3, episodes: 1 } }))
      .toBe("Silo : identifié — fiche écrite, 3 visuels, 1 épisode"); // french-ok: the rendered line
  });

  it("says why a details read failed when the cause is a provider's corrupted title", () => {
    expect(reasonInWords({ code: "step.scrape.details_failed", params: { name: "Silo", errorClass: "ProviderTitleUnreadableError" } }))
      .toBe(
        "Silo : le titre fourni par le fournisseur est corrompu : le média n'a pas été traité plutôt que rangé sous un nom abîmé. Si l'autre fournisseur le connaît, le choisir à la main avec son identifiant le traitera.", // french-ok: the rendered line
      );
  });

  it("names the class of any other failed details read", () => {
    expect(reasonInWords({ code: "step.scrape.details_failed", params: { name: "Silo", errorClass: "ReadTimeout" } }))
      .toMatch(/^Silo : .+ \(ReadTimeout\)$/);
  });

  it("draws a code it has no word for as itself, never an empty line", () => {
    expect(reasonInWords({ code: "step.sort.invented" as Schemas["StepReasonCode"], params: {} }))
      .toBe("step.sort.invented");
  });
});

describe("a passage's row", () => {
  const run = (extra: Partial<Schemas["RunSummary"]>): Schemas["RunSummary"] => ({
    runUid: "a", trigger: "completion", dryRun: false, startedAt: "2026-08-14T05:08:22+00:00", endedAt: null,
    outcome: "success", durationS: 104, kind: "pipeline", command: null, subject: null, failedStep: null,
    blockedCount: 0, steps: [{ name: "dispatch", status: "success", successCount: 1 }], ...extra,
  });

  it("counts the blocked media the run answers, never verify's errors", () => {
    expect(whatItDid(run({ blockedCount: 2 }), say)).toBe("1 rangé · 2 bloqués · 1 min 44"); // french-ok: the rendered line
  });

  it("names the step a failed run stopped on", () => {
    expect(whatItDid(run({ outcome: "error", failedStep: "verify", steps: [] }), say))
      // french-ok: the rendered line
      .toBe("arrêté à l'étape « Vérification » · 1 min 44");
  });
});

describe("one medium's passage", () => {
  const passage = (extra: Partial<Schemas["RunSummary"]>): Schemas["RunSummary"] => ({
    runUid: "a", trigger: "completion", dryRun: false, startedAt: "2026-08-14T05:08:22+00:00", endedAt: null,
    outcome: "success", durationS: 104, kind: "pipeline", command: null, subject: "Silo", failedStep: null,
    blockedCount: 1, steps: [{ name: "plex", status: "blocked", counts: { blocked: 1 } }], ...extra,
  });

  it("names the step it stayed blocked at, its one medium counted by the row's word", () => {
    expect(whatItDid(passage({}), say))
      // french-ok: the rendered line
      .toBe("arrêté à l'étape « Vérification dans Plex » · 1 min 44");
    expect(passageOutcome(passage({}))).toEqual({ word: "screens.run.outcome.blocked", tone: "warning" });
    expect(say("screens.run.outcome.blocked")).toBe("bloqué"); // french-ok: the rendered word
  });

  it("keeps a failed or a stopped passage's own word", () => {
    expect(passageOutcome(passage({ outcome: "killed" }))?.word).toBe("screens.run.outcome.killed");
    expect(passageOutcome(passage({ outcome: null }))).toBeUndefined();
  });

  it("never says « rien de nouveau » of a medium whose passage filed nothing", () => {
    expect(whatItDid(passage({ blockedCount: 0, steps: [{ name: "scrape", status: "success", successCount: 1 }] }), say))
      .toBe("1 min 44");
  });
});

describe("what the review asked of the system page's lines", () => {
  it("counts one failed run in the singular", () => {
    const rows = errorRows({ total: 1, outOf: 425, latest: { at: SINCE, runUid: "a", command: null, dryRun: false, step: null, code: null } });
    expect(rows[0].secondaryLine).toContain("1 exécution sur 425"); // french-ok: the rendered words
    expect(rows[0].secondaryLine).not.toContain("1 exécutions"); // french-ok: the rendered words
  });

  it("names a command by its words: an action's title, a job's name, a command's own", () => {
    expect(commandName("library-clean")).toBe("Supprimer les restes des disques"); // french-ok: the rendered words
    expect(commandName("follow-detect")).toBe("Détection des suivis"); // french-ok: the rendered words
    expect(commandName("prime")).toBe("Première recherche d'un suivi"); // french-ok: the rendered words
    expect(commandName("no-such-command")).toBe("no-such-command");
  });

  it("words the command a job holds the lock with", () => {
    expect(lockHolderLine({ held: true, ageS: 1, stale: false, pid: null, holder: "maintenance", command: "follow-detect", runUid: null }))
      .toBe("tenu par la commande « Détection des suivis »"); // french-ok: the rendered words
  });

  it("words the command of the errors row and of a passage", () => {
    const rows = errorRows({ total: 2, outOf: 3, latest: { at: SINCE, runUid: "a", command: "library-clean", dryRun: false, step: null, code: null } });
    expect(rows[0].secondaryLine).toContain("commande « Supprimer les restes des disques »"); // french-ok: the rendered words
    expect(whatRan({ subject: null, kind: "maintenance", command: "prime", trigger: "web" }, say as never))
      .toBe("commande « Première recherche d'un suivi »"); // french-ok: the rendered words
  });

  // « Nouvelle identification d'un titre » named no title, and nothing had been identified again.
  it("names what a command about one medium did, and the medium", () => {
    expect(whatRan({ subject: "Silo", kind: "maintenance", command: "library-rescrape-item", trigger: "system" }, say as never))
      .toBe("Actualisation des métadonnées · Silo"); // french-ok: the rendered words
  });

  it("keeps a command's closing mark on its word in the history's row name", () => {
    const label = runLabel({ startedAt: "2026-08-14T05:08:22+00:00", subject: null, kind: "maintenance", command: "prime", trigger: "web" }, say as never);
    expect(label).toContain("suivi\u00a0»");
    expect(label).toContain("«\u00a0Première");
  });

  it("names no step for a failed command whose step is its own argument line", () => {
    const line = whatItDid({
      runUid: "a", trigger: "web", dryRun: false, startedAt: "2026-08-14T05:08:22+00:00", endedAt: null,
      outcome: "error", durationS: 4, kind: "maintenance", command: "library-clean", subject: null,
      failedStep: "library-clean --apply", blockedCount: 0, steps: [],
    }, say as never);
    expect(line).toBe("4 s");
  });

  // Files gone from the disks stay in the index so that one that comes back is known again. No act clears them:
  // « à nettoyer » sent the reader looking for one, and lit the menu's badge on every screen.
  it("says files gone as a figure, with nothing to do", () => {
    const row = indexRow({ id: "soft_deleted", count: 2, state: null, parts: null, at: null, mode: null });
    expect(row.value).toBe(i18next.t("screens.system.indexSome.soft_deleted", { count: 2, figure: "2" }));
    expect(row.tone).toBe("info");
    expect(row.secondaryLine).toBe(i18next.t("screens.system.filesGoneKept"));
  });

  it("says the files with no French track as a figure, and apart how many cannot be said", () => {
    const row = indexRow({ id: "without_french", count: 2, state: null, parts: { unnamed: 1 }, at: null, mode: null });
    expect([row.value, row.tone]).toEqual([i18next.t("screens.system.indexSome.without_french", { count: 2, figure: "2" }), "info"]);
    expect(row.secondaryLine).toContain(i18next.t("screens.system.indexPart.unnamed", { count: 1, figure: "1" }));
    const none = indexRow({ id: "without_french", count: 0, state: "none", parts: { unnamed: 0 }, at: null, mode: null });
    expect([none.value, none.secondaryLine]).toEqual(["aucun", i18next.t("screens.system.indexNothing.without_french")]); // french-ok: the rendered words
  });

  it("agrees « aucun » with the two masculine figures, and keeps « aucune » for the others", () => {
    const none = (id: Schemas["IndexFact"]["id"]) =>
      indexRow({ id, count: 0, state: "none", parts: null, at: null, mode: null }).value;
    expect([none("soft_deleted"), none("unidentified")]).toEqual(["aucun", "aucun"]); // french-ok: the rendered words
    expect([none("repair_queue"), none("outbox")]).toEqual(["aucune", "aucune"]); // french-ok: the rendered words
  });

  it("names a disk in a reason as the system page names it", () => {
    expect(reasonInWords({ code: "step.dispatch.moved", params: { name: "Silo", disk: "downloads" } }))
      .toContain(diskRow({ id: "downloads", state: "room", freeBytes: null, totalBytes: null, floorBytes: 400e9 }).label);
  });

  it("seeds each dispatch reason on a disk the disks read answers", () => {
    const held = new Set(DISKS.map((disk) => disk.id));
    const named = RUNS.flatMap((run) => run.steps).flatMap((step) => (step as { reasons?: Schemas["StepReason"][] }).reasons ?? [])
      .map((reason) => reason.params.disk).filter((disk) => disk !== undefined);
    expect(named.length).toBeGreaterThan(0);
    expect(named.filter((disk) => !held.has(String(disk)))).toEqual([]);
  });

  it("says what a temporary entry is left of, not its bare prefix", () => {
    expect(orphanKind("_tmp_dispatch_")).toBe("reste d'un rangement interrompu"); // french-ok: the rendered words
    expect(orphanKind("_tmp_unknown_")).toBe("_tmp_unknown_");
  });

  it("reads the errors tally again when a run settles", () => {
    const keys = systemLiveRules.filter((rule) => rule.types.includes("RunSettled")).flatMap((rule) => rule.keys.map(String));
    expect(keys).toContain("/api/v1/system/errors");
  });

  it("reads the schedules again when a setting is saved", () => {
    const keys = systemLiveRules.filter((rule) => rule.types.includes("ConfigurationChanged")).flatMap((rule) => rule.keys.map(String));
    expect(keys).toContain("/api/v1/maintenance/schedulers");
  });
});

describe("the lines drawn again, as every re-read draws them", () => {
  it("build no formatter a second time", () => {
    const draw = () => [
      indexRow({ id: "items", count: 1863, state: null, parts: { files: 97999 }, at: null, mode: null }),
      indexRow({ id: "last_scan", count: null, state: "succeeded", parts: null, at: SINCE, mode: "full" }),
    ];
    const first = draw();
    const built = [vi.spyOn(Intl, "DateTimeFormat"), vi.spyOn(Intl, "NumberFormat")];
    expect(draw()).toEqual(first);
    expect(built.map((spy) => spy.mock.calls.length)).toEqual([0, 0]);
    built.forEach((spy) => spy.mockRestore());
  });
});

describe("what a failed command's errors row names", () => {
  it("names no step for a step that is the command's own argument line", () => {
    const rows = errorRows({
      total: 1, outOf: 2,
      latest: { at: SINCE, runUid: "a", command: "library-clean", dryRun: false, step: "library-clean --apply", code: null },
    });
    expect(rows[0].secondaryLine).not.toContain("--apply");
    expect(rows[0].secondaryLine).not.toContain("étape"); // french-ok: the rendered word it must not draw
  });

  it("says what a hidden temporary entry is left of", () => {
    expect(orphanKind(".tmp_replace_old_"))
      .toBe("ancienne version mise de côté par un remplacement interrompu"); // french-ok: the rendered words
  });
});

describe("one case for command names", () => {
  it("starts every recorded command's word with a capital, as the jobs' names do", () => {
    for (const id of ["prime", "acquisition-rescrape", "acquisition-requeue", "pipeline-queue", "scrape-resolve", "dispatch"]) {
      const name = commandName(id);
      expect(name.charAt(0)).toBe(name.charAt(0).toUpperCase());
    }
  });
});

describe("a recommendation source's row (row 916)", () => {
  const AT = 1_786_347_600;

  it("says the source refuses our key, in alert, and when it was last tried", () => {
    expect(sourceRow({ provider: "trakt", outcome: "refused", httpStatus: 403, at: AT })).toEqual({
      label: "Trakt (suggestions)",
      value: "refuse notre clé", // french-ok: the rendered words
      tone: "alert",
      secondaryLine: `dernier essai ${momentOf(AT)}`,
    });
  });

  it.each([
    ["answered", "répond", "success"], // french-ok: the rendered words
    ["unreachable", "ne répond pas", "alert"], // french-ok: the rendered words
  ] as const)("words %s from the served code", (outcome, value, tone) => {
    expect(sourceRow({ provider: "trakt", outcome, httpStatus: null, at: AT })).toMatchObject({ value, tone });
  });

  it("carries no last try for a source never asked", () => {
    expect(sourceRow({ provider: "trakt", outcome: "never_asked", httpStatus: null, at: null })).toEqual({
      label: "Trakt (suggestions)",
      value: "jamais interrogé", // french-ok: the rendered words
      tone: "neutral",
      secondaryLine: undefined,
    });
  });
});

// Preprod reading of 2026-12-26.
describe("what the preprod reading asked of the system page's rows", () => {
  const job = (extra: Partial<Schemas["SchedulerFact"]>): Schemas["SchedulerFact"] => ({
    id: "follow-detect", enabled: true, cron: "30 3 * * *", lastAt: SINCE, lastOutcome: "success",
    lastRunUid: "a", nextAt: SINCE + 3600, state: "on_time", command: "follow-detect", offBy: null, ...extra,
  });

  // A job on time whose last pass failed wore the green « à l'heure »: the failure stood on the grey line alone.
  it.each(["error", "killed"] as const)("a job on time whose last pass ended %s wears the failure, never the green pill", (lastOutcome) => {
    const row = schedulerRow(job({ lastOutcome }));
    expect(row.value).toBe(i18next.t("screens.system.schedulerFailed"));
    expect(row.tone).toBe("alert");
    // ITS PUNCTUALITY IS STILL SAID, on the second line.
    expect(row.secondaryLine).toContain(i18next.t("states.on_time"));
    expect(row.secondaryLine).toContain("dernier passage en échec : "); // french-ok: the rendered words
  });

  it("a job whose last pass stayed incomplete warns, and one that went well keeps its punctuality", () => {
    expect(schedulerRow(job({ lastOutcome: "incomplete" }))).toMatchObject(
      { value: i18next.t("screens.system.schedulerIncomplete"), tone: "warning" });
    expect(schedulerRow(job({}))).toMatchObject({ value: i18next.t("states.on_time"), tone: "success" });
    // A LATE JOB IS LATE FIRST: its last pass is old news.
    expect(schedulerRow(job({ state: "late", lastOutcome: "error" })).value).toBe(i18next.t("states.late"));
  });

  // Every failed passage read « une étape a échoué », a refused configuration and a health check's findings included.
  it.each([
    ["health_anomalies", "le contrôle de santé a relevé des anomalies"], // french-ok: the rendered words
    ["config_invalid", "la configuration des fournisseurs est invalide"], // french-ok: the rendered words
    ["job_failed", "la tâche s'est arrêtée sur une erreur"], // french-ok: the rendered words
  ])("words the latest failure's own cause (%s), never a crashed step", (code, words) => {
    const rows = errorRows({ total: 1, outOf: 9, latest: { at: SINCE, runUid: "a", command: "health-check", dryRun: false, step: null, code } });
    expect(rows[0].secondaryLine).toContain(words);
    expect(rows[0].secondaryLine).not.toContain("une étape a échoué"); // french-ok: the words of another cause
    expect(rows[0].secondaryLine).not.toContain(code);
  });

  it("prints no bare code for a cause it has no short word for", () => {
    const rows = errorRows({ total: 1, outOf: 9, latest: { at: SINCE, runUid: "a", command: null, dryRun: false, step: "ingest", code: "ingest_refused" } });
    expect(rows[0].secondaryLine).not.toContain("ingest_refused");
    expect(rows[0].secondaryLine).toContain("une étape a échoué"); // french-ok: the rendered words
  });

  // The outbox's pill was the generic « à nettoyer » beside « 1 écriture à propager », with no act named: nothing
  // cleans it, the index's next write propagates it.
  it("says pending writes wait, and what propagates them, never « à nettoyer »", () => {
    const row = indexRow({ id: "outbox", count: 1, state: null, parts: null, at: null, mode: null });
    expect(row.value).toBe(i18next.t("screens.system.outboxWaiting"));
    expect(row.value).not.toBe(i18next.t("states.to_clean"));
    // PROPAGATED BY ITSELF: nobody has anything to do about it, so it is drawn as a figure and not as a warning.
    expect(row.tone).toBe("info");
    expect(row.secondaryLine).toContain("1 écriture à propager"); // french-ok: the rendered words
    expect(row.secondaryLine).toContain(i18next.t("screens.system.outboxPropagatedBy"));
    // THE OTHER FIGURES KEEP THEIR WORD.
    expect(indexRow({ id: "repair_queue", count: 2, state: "to_clean", parts: null, at: null, mode: null }).value)
      .toBe(i18next.t("states.to_clean"));
  });

  // The preprod's reading: one write had waited since three days before, and the row said « 1 écriture à
  // propager » as of a write published a second ago. The contract now serves when the oldest was published.
  it("says since when the oldest pending write waits", () => {
    const published = Date.UTC(2031, 0, 5, 10, 30) / 1000;
    const row = indexRow({ id: "outbox", count: 1, state: null, parts: null, at: published, mode: null });
    expect(row.secondaryLine).toContain(i18next.t("screens.system.outboxOldest", { moment: momentOf(published) }));
    // NO MOMENT SERVED, NONE SAID: the line keeps its two parts.
    const unsaid = indexRow({ id: "outbox", count: 1, state: null, parts: null, at: null, mode: null });
    expect(unsaid.secondaryLine).not.toContain("depuis"); // french-ok: the rendered words
  });

  // « 2,9 To » for 3 147 534 663 680 bytes: the division is binary (the floor's), the name was the decimal unit's.
  it("labels a disk's binary figures as binary, as Trackers does", () => {
    const row = diskRow({ id: "Disk2", state: "room", freeBytes: 335e9, totalBytes: 3147534663680, floorBytes: 400 * GIB });
    expect(flat(row.secondaryLine)).toBe("312 Gio libres sur 2,9 Tio · seuil 400 Gio"); // french-ok: the rendered line
  });
});
