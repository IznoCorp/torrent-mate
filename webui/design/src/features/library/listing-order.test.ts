// A range of ticks follows the listing as it is drawn, whichever end comes first, and never crosses an unread row.
import { describe, expect, it } from "vitest";
import { publishListing, rowsBetween } from "./listing-order";
import type { Row } from "./library-rows";

const row = (id: number) => ({ title: "One Title", kind: "movie", ids: { tmdb: id } }) as unknown as Row;
const LISTING = [row(4), row(2), row(9), row(7)];
const ids = (rows: Row[] | "unread" | null) => (Array.isArray(rows) ? rows.map((one) => one.ids?.tmdb) : rows);

describe("a stretch of the listing", () => {
  it("is every row between two media, both included, in either direction", () => {
    publishListing({ count: 4, rowAt: (rank) => LISTING[rank] });
    expect(ids(rowsBetween("tmdb:2", "tmdb:7"))).toEqual([2, 9, 7]);
    expect(ids(rowsBetween("tmdb:7", "tmdb:2"))).toEqual([2, 9, 7]);
  });

  it("is nothing where the listing does not show one of them", () => {
    publishListing({ count: 4, rowAt: (rank) => LISTING[rank] });
    expect(rowsBetween("tmdb:2", "tmdb:1000")).toBeNull();
  });

  it("is refused where a row between is not read yet", () => {
    publishListing({ count: 4, rowAt: (rank) => (rank === 2 ? undefined : LISTING[rank]) });
    expect(rowsBetween("tmdb:2", "tmdb:7")).toBe("unread");
  });
});
