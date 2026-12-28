// The mock's settings catalogue follows the server's: the four orders of providers no code reads (row 808) are not
// served as settings, so no named state of Réglages draws a dead setting as a live one.
import { describe, expect, it } from "vitest";
import SETTINGS from "./seeds/settings.json";

const UNREAD = ["movie_scraping", "series_scraping", "recommendations", "notations"];

describe("the mock's settings seed", () => {
  it("holds none of the metadata switches and languages nothing reads", () => {
    const keys = SETTINGS.flatMap((topic) => topic.settings.map((setting) => setting.key));

    expect(keys.filter((key) => /^metadata\.(providers|defaults)\./.test(key))).toEqual([]);
  });

  it("serves no order of providers that no code reads", () => {
    const keys = SETTINGS.flatMap((topic) => topic.settings.map((setting) => setting.key));

    expect(keys.filter((key) => UNREAD.some((order) => key.startsWith(`metadata.priorities.${order}.`)))).toEqual([]);
  });

  it("still serves the one order that is read", () => {
    const keys = SETTINGS.flatMap((topic) => topic.settings.map((setting) => setting.key));

    expect(keys).toContain("metadata.priorities.episode_scraping.tvdb");
  });
});
