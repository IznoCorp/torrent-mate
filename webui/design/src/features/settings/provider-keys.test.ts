// A metadata provider listed while its key is absent says it cannot run, and why (dev audit D23, DOIT-2).
//
// WHAT THIS HOLDS: which rows carry the statement. The rule is the engine's own (`PROVIDER_CREDS`): a provider runs
// only when a chain lists it AND its credential is present. No switch is one of them: none was ever read.
import { describe, expect, it } from "vitest";
import { missingKeyOf } from "./provider-keys";
import type { Secret, Setting } from "./types";

/** One setting of the metadata file. */
const row = (key: string, raw: unknown, type = "boolean"): Setting => ({ file: "metadata", key, type, raw }) as Setting;

const OMDB_PRIORITY = row("metadata.priorities.episode_scraping.omdb", 1, "number");
const IMDB_CHAIN = row("providers.RatingProvider.imdb", 1, "number");
const TMDB_CHAIN = row("providers.Searchable.tmdb", 1, "number");

const secrets = (...entries: [string, boolean][]): Secret[] => entries.map(([key, defined]) => ({ key, defined }));

describe("missingKeyOf", () => {
  const held = secrets(["TMDB_API_KEY", true], ["OMDB_API_KEY", false], ["TRAKT_CLIENT_ID", false]);

  it("names the absent key on a provider's place in an order", () => {
    expect(missingKeyOf(OMDB_PRIORITY, held)).toBe("OMDB_API_KEY");
  });

  it("names it on a chain that lists the provider, a facade's key being its source's", () => {
    expect(missingKeyOf(IMDB_CHAIN, held)).toBe("OMDB_API_KEY");
  });

  it("says nothing of a provider whose key is set", () => {
    expect(missingKeyOf(TMDB_CHAIN, held)).toBeNull();
  });

  it("says nothing of a setting that is no provider's, or while the secrets are not read", () => {
    expect(missingKeyOf(row("metadata.season_pack_policy.enabled", true), held)).toBeNull();
    expect(missingKeyOf(OMDB_PRIORITY, [])).toBeNull();
  });
});
