// Système's lines are composed HERE, from the facts the server answers (K8-G1, G2, G8, G9, G10).
//
// WHAT MAKES THIS NON-VACUOUS. Every expectation is a whole sentence of the committed
// French resource, rebuilt from the fact's own figures: a composition that dropped a
// figure, printed a code or kept a sentence the wire used to carry fails by the string.
import { describe, expect, it } from "vitest";
import i18next from "../../lib/unit-words";
import { momentOf } from "../../lib/clock";
import type { Schemas } from "../../lib/contract-schemas";
import {
  dependencyRow,
  diskRow,
  errorRows,
  indexRow,
  lockHolderLine,
  schedulerRow,
  serviceRow,
} from "./compose";
import { reasonInWords } from "./reasons";
import { whatItDid } from "./run-list";

await i18next.changeLanguage("fr");

const SINCE = Date.parse("2026-08-10T07:36:00Z") / 1000;
const AGO_3_DAYS = 3 * 86400 + 60;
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

  it("never calls what was not looked at « joignable »", () => {
    const row = serviceRow({ id: "web", state: "unknown", since: null, checkedAt: SINCE });
    expect(row).toMatchObject({ value: "inconnu", tone: "neutral" }); // french-ok: the rendered words
    expect(row.secondaryLine).toBe(`vu pour la dernière fois : ${momentOf(SINCE)}`); // french-ok: the rendered words
  });
});

describe("a disk", () => {
  it("composes the free space, the size and the fill from the byte counts", () => {
    const row = diskRow({ id: "Disk2", state: "nearly_full", freeBytes: 335e9, totalBytes: 4.1e12 });
    expect(row).toMatchObject({ label: "Disk2", value: "bientôt plein", tone: "warning" }); // french-ok: the rendered words
    expect(flat(row.secondaryLine)).toBe("335 Go libres · 4,1 To · rempli à 92 %"); // french-ok: the rendered line
  });

  it("says a volume that is not mounted, and invents no figure for it", () => {
    const row = diskRow({ id: "downloads", state: "offline", freeBytes: null, totalBytes: null });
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
    expect(flat(row.secondaryLine)).toBe("97 999 fichiers · 1 018 films · 845 séries"); // french-ok: the rendered line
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
});

describe("a scheduled job", () => {
  const job = (extra: Partial<Schemas["SchedulerFact"]>): Schemas["SchedulerFact"] => ({
    id: "grab", enabled: true, cron: "20 3,15 * * *", lastAt: SINCE, lastOutcome: "success",
    lastRunUid: "a", nextAt: SINCE + 3600, state: "on_time", ...extra,
  });

  it("composes its cadence and its last pass", () => {
    const row = schedulerRow(job({}));
    // french-ok: the rendered words
    expect(row).toMatchObject({ label: "Récupération des releases", value: "à l'heure", tone: "success" });
    expect(row.secondaryLine).toBe(`à 03 h 20 et 15 h 20 · dernier passage : ${momentOf(SINCE)}`); // french-ok: the rendered line
  });

  it("says how long ago a late job last ran, and that a failed pass failed", () => {
    const now = (SINCE + AGO_3_DAYS) * 1000;
    expect(schedulerRow(job({ state: "late" }), now).secondaryLine)
      .toBe("à 03 h 20 et 15 h 20 · dernier passage : il y a 3 jours"); // french-ok: the rendered line
    expect(schedulerRow(job({ lastOutcome: "error" })).secondaryLine)
      .toContain("dernier passage en échec : "); // french-ok: the rendered words
  });

  it("says a job switched off is off, and one that never ran", () => {
    const row = schedulerRow(job({ enabled: false, lastAt: null, lastOutcome: null, lastRunUid: null, nextAt: null }));
    expect(row).toMatchObject({ value: "inactif", tone: "neutral" }); // french-ok: the rendered words
    expect(row.secondaryLine).toContain("dernier passage : aucun"); // french-ok: the rendered words
  });
});

describe("the errors", () => {
  it("composes the tally and the latest failure from facts", () => {
    const rows = errorRows({
      total: 14, outOf: 425,
      latest: { at: SINCE, runUid: "a", command: "grab", step: "grab", code: "step_error" },
    });
    expect(rows).toHaveLength(1);
    expect(rows[0]).toMatchObject({ value: "des erreurs", tone: "alert" }); // french-ok: the rendered words
    expect(rows[0].secondaryLine).toBe(
      `14 exécutions sur 425 · la dernière ${momentOf(SINCE)} — commande grab, ` // french-ok: the rendered line
      + "étape « Récupération », une étape a planté"); // french-ok: the rendered line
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
      .toBe("tenu par la commande « Nettoyer les disques »"); // french-ok: the rendered words
  });

  it("says nothing of a free lock", () => {
    expect(lockHolderLine(lock({ held: false, holder: null }))).toBeUndefined();
  });
});

describe("a step's reason", () => {
  it("words the code with its facts, the checks named", () => {
    expect(reasonInWords({ code: "step.verify.blocked", params: { name: "Silo", checks: ["video_present", "nfo_valid"] } }))
      .toBe("Silo : bloqué par la vérification — vidéo présente, fiche valide"); // french-ok: the rendered line
  });

  it("counts what was scraped", () => {
    expect(reasonInWords({ code: "step.scrape.scraped", params: { name: "Silo", nfo: 1, artwork: 3, episodes: 1 } }))
      .toBe("Silo : identifié — fiche écrite, 3 visuels, 1 épisode"); // french-ok: the rendered line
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
  const say = i18next.t.bind(i18next) as unknown as Parameters<typeof whatItDid>[1];

  it("counts the blocked media the run answers, never verify's errors", () => {
    expect(whatItDid(run({ blockedCount: 2 }), say)).toBe("1 rangé · 2 bloqués · 1 min 44"); // french-ok: the rendered line
  });

  it("names the step a failed run stopped on", () => {
    expect(whatItDid(run({ outcome: "error", failedStep: "verify", steps: [] }), say))
      // french-ok: the rendered line
      .toBe("arrêté à l'étape « Vérification » · 1 min 44");
  });
});
