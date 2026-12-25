// A metadata provider shown enabled while its key is absent says it cannot run, and why (dev audit D23, DOIT-2).
//
// WHAT THIS HOLDS: which rows carry the statement. OMDb was « Activé · actif » and first in « Notations » while its
// key was not provisioned, so nothing said it was never called. The rule is the engine's own (`PROVIDER_CREDS`):
// a provider runs only when it is enabled AND its credential is present.
import { describe, expect, it } from "vitest";
import { missingKeyOf } from "./provider-keys";
import type { Secret, Setting } from "./types";

/** One setting of the metadata file. */
const row = (key: string, raw: unknown, type = "boolean"): Setting => ({ file: "metadata", key, type, raw }) as Setting;

const OMDB_ENABLED = row("metadata.providers.omdb.enabled", true);
const OMDB_PRIORITY = row("metadata.priorities.episode_scraping.omdb", 1, "number");
const TMDB_ENABLED = row("metadata.providers.tmdb.enabled", true);
const SETTINGS = [OMDB_ENABLED, OMDB_PRIORITY, TMDB_ENABLED, row("metadata.providers.trakt.enabled", false)];

const secrets = (...entries: [string, boolean][]): Secret[] => entries.map(([key, defined]) => ({ key, defined }));
const NO_EDITS = new Map<string, unknown>();

describe("missingKeyOf", () => {
  const held = secrets(["TMDB_API_KEY", true], ["OMDB_API_KEY", false], ["TRAKT_CLIENT_ID", false]);

  it("names the absent key on an enabled provider's switch", () => {
    expect(missingKeyOf(OMDB_ENABLED, SETTINGS, held, NO_EDITS)).toBe("OMDB_API_KEY");
  });

  it("names it on the provider's priority rows too, since the provider is the one that cannot run", () => {
    expect(missingKeyOf(OMDB_PRIORITY, SETTINGS, held, NO_EDITS)).toBe("OMDB_API_KEY");
  });

  it("says nothing of a provider whose key is set", () => {
    expect(missingKeyOf(TMDB_ENABLED, SETTINGS, held, NO_EDITS)).toBeNull();
  });

  it("says nothing of a provider switched off: it is not shown enabled", () => {
    const trakt = SETTINGS[3];
    expect(missingKeyOf(trakt, SETTINGS, held, NO_EDITS)).toBeNull();
  });

  it("follows a pending edit: a switch just turned on lacks its key at once", () => {
    const trakt = SETTINGS[3];
    const turnedOn = new Map<string, unknown>([["metadata:metadata.providers.trakt.enabled", true]]);
    expect(missingKeyOf(trakt, SETTINGS, held, turnedOn)).toBe("TRAKT_CLIENT_ID");
  });

  it("says nothing of a setting that is no provider's, or while the secrets are not read", () => {
    expect(missingKeyOf(row("metadata.cache.ttl", 5, "number"), SETTINGS, held, NO_EDITS)).toBeNull();
    expect(missingKeyOf(OMDB_ENABLED, SETTINGS, [], NO_EDITS)).toBeNull();
  });
});
