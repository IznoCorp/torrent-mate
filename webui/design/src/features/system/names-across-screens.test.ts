// One thing carries one name on every screen (preprod reading of 2026-12-26).
//
// Système named a scheduled job after its command (« Rafraîchir le catalogue diffusé », « Indexer la médiathèque ·
// analyse complète ») while Réglages named the same job's schedule « Rafraîchissement du catalogue diffusé » and
// « Analyse complète de l'index »; a tracker's panel said « Temps de seed minimal » over the setting Réglages calls
// « Durée de partage minimale ».
//
// WHAT MAKES THIS NON-VACUOUS. Every seeded job is named through the two screens' own functions and the two
// names are compared whole: a job renamed on one side alone fails by its string.
import { describe, expect, it } from "vitest";
import i18next from "../../lib/unit-words";
import type { Schemas } from "../../lib/contract-schemas";
import SCHEDULERS from "../../mocks/seeds/schedulers.json";
import { settingSubject } from "../settings/labels";
import { schedulerRow } from "./compose";

await i18next.changeLanguage("fr");

const JOBS = SCHEDULERS as unknown as Schemas["SchedulerFact"][];

describe("a scheduled job's name", () => {
  it.each(JOBS.map((job) => [job.id, job] as const))("%s: is the same on the machine's page and on its schedule in the settings", (id, job) => {
    const inSettings = settingSubject({ key: `schedules.jobs.${id}.cron` } as never);
    expect(inSettings).not.toBe(id);
    expect(schedulerRow(job).label).toBe(inSettings);
  });
});

describe("a tracker's seed time", () => {
  it("is named on its panel as its setting is in the settings", () => {
    expect(i18next.t("screens.trackers.minSeedTime")).toBe(i18next.t("settings.labels.min_seed_time"));
  });
});
