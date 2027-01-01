// The sheet of a show that only shares its title with a followed one is not followed.
import { expect, it } from "vitest";
import { followOf } from "./follow-of";

const FOLLOWS = [{ title: "Invented Twin", year: 2026, kind: "show" as const, ids: { tmdb: 1001 } }];

it("reads the year where no catalogue numbers both", () => {
  expect(followOf(FOLLOWS, "Invented Twin", { tvdb: 7 }, 2019)).toBeUndefined();
  expect(followOf(FOLLOWS, "Invented Twin", { tvdb: 7 }, 2026)).toBe(FOLLOWS[0]);
});
