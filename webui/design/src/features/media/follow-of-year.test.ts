// The sheet of a show that only shares its title with a followed one is not followed.
import { expect, it } from "vitest";
import { followOf } from "./follow-of";

const FOLLOWS = [{ title: "Invented Twin", year: 2026, kind: "show" as const, ids: { tmdb: 1001 } }];

it("reads the year where no catalogue numbers both", () => {
  expect(followOf(FOLLOWS, { title: "Invented Twin", kind: "show", ids: { tvdb: 7 }, year: 2019 })).toBeUndefined();
  expect(followOf(FOLLOWS, { title: "Invented Twin", kind: "show", ids: { tvdb: 7 }, year: 2026 })).toBe(FOLLOWS[0]);
});
