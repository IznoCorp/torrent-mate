// A machine's alert kept from its push is readable in « Avis » (journeys of 2026-12-25).
//
// A full-disk warning left no trace once the disk was back over its floor: the push was sent and listed
// nowhere. The server now keeps every `system.*` push as a notice under the push's own code; this holds that
// each such code the contract can serve is worded, from the push's own words, and that a scheduled job is named.
import { describe, expect, it } from "vitest";
import i18next from "i18next";
import "../../i18n";
import contract from "../../../../../contract/openapi.json";
import EN from "../../i18n/en.json";
import FR from "../../i18n/fr.json";
import { noticeInWords } from "./notice-words";

type Schema = { enum?: string[] };
const schemas = (contract as unknown as { components: { schemas: Record<string, Schema> } }).components.schemas;
const NOTICE_CODES = schemas.NoticeCode?.enum ?? [];
const PUSH_CODES = new Set(schemas.PushCode?.enum ?? []);

/** Every parameter a kept push may carry, so that no placeholder survives a code's words. */
const PARAMS = { step: "scrape", job: "search", disk: "Disk 2", item: "Dune", service: "plex", count: "4", device: "Firefox" };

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
    expect(said).toContain(catalogue.push.jobs.search);
    expect(said).toContain(catalogue.push.system.run_failed.job.title);
  });

  it("names every scheduled job as the System screen names it", () => {
    expect(catalogue.push.jobs).toEqual(catalogue.screens.system.job);
  });
});

describe("the notice codes", () => {
  it("hold every system push code, so that no kept push is refused by its own read", () => {
    const system = [...PUSH_CODES].filter((code) => code.startsWith("system."));
    expect(system.length).toBeGreaterThan(0);
    for (const code of system) expect(NOTICE_CODES).toContain(code);
  });
});
