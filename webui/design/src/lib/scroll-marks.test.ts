// Where each landmark of a sorted list starts.
import { describe, expect, it } from "vitest";
import { letterMarks, monthMarks } from "./scroll-marks";

describe("the landmarks of a list", () => {
  it("marks the first row of each letter, whichever way the list runs", () => {
    expect(letterMarks(["22.11.63", "Alien", "Les Affranchis", "Dune"]).marks)
      .toEqual([{ value: "#", position: 0 }, { value: "A", position: 1 }, { value: "D", position: 3 }]);
    expect(letterMarks(["Dune", "Alien"]).marks).toEqual([{ value: "D", position: 0 }, { value: "A", position: 1 }]);
  });

  it("marks months, the undated rows under a mark of their own", () => {
    const noon = (month: number) => new Date(2026, month, 15, 12).getTime() / 1000;
    expect(monthMarks([noon(11), noon(11), noon(9), null, null]))
      .toEqual({ by: "month", marks: [{ value: "2026-12", position: 0 }, { value: "2026-10", position: 2 }, { value: "", position: 3 }] });
    expect(monthMarks(["2027-01-03"]).marks).toEqual([{ value: "2027-01", position: 0 }]);
  });
});
