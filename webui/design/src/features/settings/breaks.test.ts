// Finding 14 of the rehearsal's screen reading: a long address in Réglages was cut in the middle of a word.
import { describe, expect, it } from "vitest";
import { KEY_BREAKS, VALUE_BREAKS } from "./breaks";

describe("where a setting's value may break", () => {
  it("cuts an address after its scheme, after each dot of its host and before its port", () => {
    expect("https://media.example.test:32400/web".split(VALUE_BREAKS))
      .toEqual(["https:/", "/", "media.", "example.", "test", ":32400/", "web"]);
  });

  it("still cuts a path between its parts and an expression at its operators", () => {
    expect("/srv/media_library/films".split(VALUE_BREAKS)).toEqual(["/", "srv/", "media_", "library/", "films"]);
    expect("a=b+c[0]".split(VALUE_BREAKS)).toEqual(["a=", "b+", "c", "[0]"]);
  });

  it("adds no cut to a sentence: its spaces are its own", () => {
    expect("chaque jour à 03 h 00".split(VALUE_BREAKS)).toEqual(["chaque jour à 03 h 00"]); // french-ok: a rendered schedule, as the row draws it
  });
});

describe("where a setting's key may break", () => {
  it("cuts after each segment and each word", () => {
    expect("tracker.providers.example.min_ratio".split(KEY_BREAKS))
      .toEqual(["tracker.", "providers.", "example.", "min_", "ratio"]);
  });
});
