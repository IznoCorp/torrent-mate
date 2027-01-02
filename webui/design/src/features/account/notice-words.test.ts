// A machine's alert kept from its push is readable in « Avis » (journeys of 2026-12-25).
//
// A full-disk warning left no trace once the disk was back over its floor: the push was sent and listed
// nowhere. The server now keeps every `system.*` push as a notice under the push's own code; this holds that
// each such code the contract can serve is worded, and that a scheduled job is named.
//
// A NOTICE OF A STATE OUTLIVES IT (preprod, 2026-12-29): « il reste arrêté » stood over an engine that answered.
// Such a notice is worded in the past, and says that the state ended where the application reads that it did.
import { describe, expect, it } from "vitest";
import i18next from "i18next";
import "../../i18n";
import contract from "../../../../../contract/openapi.json";
import EN from "../../i18n/en.json";
import FR from "../../i18n/fr.json";
import { noticeInWords } from "./notice-words";
import { endedSince, type StateFacts } from "./notice-state";

type Schema = { enum?: string[] };
const schemas = (contract as unknown as { components: { schemas: Record<string, Schema> } }).components.schemas;
const NOTICE_CODES = schemas.NoticeCode?.enum ?? [];
const PUSH_CODES = new Set(schemas.PushCode?.enum ?? []);

/** Every parameter a kept push may carry, so that no placeholder survives a code's words. */
const PARAMS = {
  step: "scrape", job: "search", disk: "Disk 2", item: "Dune", service: "plex", count: "4", device: "Firefox",
  title: "Dune", stopped: "Dune.2021.1080p", release: "Dune.2021.720p", tracker: "c411", ratio: "0.9",
  titles: "Alpha, Beta", others: "4", episode: "S01E02", first: "S01E02", last: "E04", quality: "2160p",
};

describe.each([
  ["fr", FR],
  ["en", EN],
] as const)("a notice, read in %s", (language, catalogue) => {
  it.each(NOTICE_CODES)("words %s, never the generic line nor a bare code", async (code) => {
    await i18next.changeLanguage(language);
    const said = noticeInWords({ code: code as never, params: PARAMS });
    expect(said).not.toBe(catalogue.push.generic.body);
    expect(said).not.toContain(code);
    expect(said).not.toContain("{{");
  });

  it("names a failed scheduled job in words, never by its id", async () => {
    await i18next.changeLanguage(language);
    const said = noticeInWords({ code: "system.run_failed.job" as never, params: { job: "search" } });
    expect(said).toContain(catalogue.screens.system.job.search);
    expect(said).toContain(catalogue.push.system.run_failed.job.title);
  });

  // THE NOTICE OF A STATE HAS ITS OWN LINE, which printed the engine's ids: « supervisor », « tmdb ».
  it("names a step and a service as the screens name them", async () => {
    await i18next.changeLanguage(language);
    expect(noticeInWords({ code: "system.run_failed" as never, params: { step: "dispatch" } })).toContain(catalogue.screens.run.step.dispatch);
    expect(noticeInWords({ code: "system.service_down" as never, params: { service: "supervisor, tmdb" } }))
      .toContain(`${catalogue.screens.system.service.supervisor}, TMDB`);
    expect(noticeInWords({ code: "system.service_down" as never, params: { service: "app.db, PM2" } }))
      .toContain(`${catalogue.screens.system.dependency["app.db"]}, ${catalogue.screens.system.dependency.PM2}`);
    expect(noticeInWords({ code: "system.service_down" as never, params: { service: "un.known" } })).toContain("un.known");
  });
});

/** The notices of a state, which may have ended since. */
const OF_A_STATE = NOTICE_CODES.filter((code) => /^system\.(supervisor|disk_full|service_down)/.test(code));

describe("a notice of a state", () => {
  it.each(OF_A_STATE)("says %s as of its date, never with the push's present tense", async (code) => {
    await i18next.changeLanguage("fr");
    const said = noticeInWords({ code: code as never, params: PARAMS });
    expect(said).not.toMatch(/\b(est|sont|reste|répond|refuse|attend|ne peut)\b/); // french-ok: the verbs of the present
  });

  const AT = 1_800_000_000;
  const facts = (extra: Partial<StateFacts> = {}): StateFacts => ({
    components: [
      { id: "supervisor", state: "reachable", checkedAt: AT + 60 }, { id: "plex", state: "reachable", checkedAt: AT + 60 },
    ],
    disks: [{ id: "Disk 2", state: "room" }, { id: "Disk 3", state: "offline" }], disksReadAt: AT + 60, ...extra,
  });
  const ended = (code: string, params: Record<string, string> = {}, read = facts()) =>
    endedSince({ code: code as never, params, createdAt: AT }, read);

  it("says that the state ended, where the application reads that it did", async () => {
    await i18next.changeLanguage("fr");
    expect(ended("system.supervisor.boot_refused")).toBe("Il a redémarré depuis."); // french-ok: the rendered line
    expect(ended("system.supervisor_down")).not.toBeNull();
    expect(ended("system.service_down", { service: "plex" })).not.toBeNull();
    expect(ended("system.service_down.key_refused", { service: "plex" })).not.toBeNull();
    expect(ended("system.disk_full", { disk: "Disk 2" })).not.toBeNull();
    expect(ended("system.service_down.disk_unmounted", { disk: "Disk 2" })).not.toBeNull();
  });

  it("claims no end that nothing read establishes", () => {
    const down = [{ id: "supervisor", state: "offline" as const, checkedAt: AT + 60 }];
    expect(ended("system.supervisor_down", {}, facts({ components: down }))).toBeNull();
    // LOOKED AT BEFORE THE NOTICE: the answer is the one the notice contradicts.
    expect(ended("system.supervisor_down", {}, facts({ components: [{ id: "supervisor", state: "reachable", checkedAt: AT - 1 }] }))).toBeNull();
    expect(ended("system.disk_full", { disk: "Disk 2" }, facts({ disksReadAt: AT - 1 }))).toBeNull();
    expect(ended("system.service_down", { service: "omdb" })).toBeNull();
    expect(ended("system.disk_full", { disk: "elsewhere" })).toBeNull();
    expect(ended("system.service_down.disks_unmounted", { disk: "Disk 2, Disk 3" })).toBeNull();
    // THE FLOOR A FOLLOWED DOWNLOAD NEEDS is not the one the disk's state is read under.
    expect(ended("system.disk_full.followed", { disk: "Disk 2", item: "Dune" })).toBeNull();
    expect(ended("system.run_failed", { step: "scrape" })).toBeNull();
    expect(ended("system.supervisor_down", {}, { components: [], disks: [], disksReadAt: 0 })).toBeNull();
  });
});

describe("the notice codes", () => {
  it("hold every code a push may wait for the morning under, so that the group's things are all listed", () => {
    const held = [...PUSH_CODES].filter((code) => !code.startsWith("night."));
    for (const code of held) expect(NOTICE_CODES).toContain(code);
  });

  it("hold every system push code, so that no kept push is refused by its own read", () => {
    const system = [...PUSH_CODES].filter((code) => code.startsWith("system."));
    expect(system.length).toBeGreaterThan(0);
    for (const code of system) expect(NOTICE_CODES).toContain(code);
  });
});
