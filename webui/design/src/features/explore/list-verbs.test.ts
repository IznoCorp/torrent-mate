// The pills of an exploration list: what their panel asks, what each answer writes on the address, what the pill says.
import { beforeEach, describe, expect, it } from "vitest";

import i18next from "../../i18n";
import type { Choice, PanelBlock } from "../../ui/panel/contract";
import { publishList, type ListPage } from "./list-page";
import { filterChange, filterPanel } from "./list-verbs";
import { filterWords } from "./list-zone";
import type { ExploreView } from "./view";

const PERSON: ListPage = {
  view: {}, onView: () => {}, kinds: ["movie", "show"], jobs: { offered: ["acting", "directing"], opening: "acting" },
  possession: true, catalogue: false, whole: true, count: (view: ExploreView) => (view.kind === "show" ? 2 : 9),
};
const groups = () => (filterPanel()?.blocs ?? []) as Extract<PanelBlock, { type: "choices" }>[];
const inForce = (options: readonly Choice[]) => options.filter((one) => one.checked).map((one) => one.target["explore-filter"]);

beforeEach(async () => {
  await i18next.changeLanguage("en");
});

describe("the filter panel", () => {
  it("asks a person's list its kinds, what is held and the job, the answers in force checked", () => {
    publishList({ ...PERSON, view: { only: "missing" } });
    expect(groups().map((one) => inForce(one.options))).toEqual([["kind:"], ["only:missing"], ["job:acting"]]);
  });

  it("says what each answer would keep, save where the server has to be asked", () => {
    publishList(PERSON);
    const [kinds, , jobs] = groups();
    expect(kinds.options.map((one) => one.hint)).toEqual(["9 titles", "9 titles", "2 titles"]);
    expect(jobs.options.every((one) => one.hint === undefined)).toBe(true);
  });

  it("asks a studio its year and how wide it reads, and leaves out a question with one answer", () => {
    publishList({ ...PERSON, kinds: ["show"], jobs: undefined, catalogue: true, view: { year: 2019 } });
    expect(groups().map((one) => inForce(one.options))).toEqual([["only:all"], ["year:2019"], ["all:"]]);
  });
});

describe("an answer", () => {
  it("writes its field, and takes it off at the opening one", () => {
    publishList(PERSON);
    expect(filterChange("kind:show")).toEqual({ kind: "show" });
    expect(filterChange("kind:")).toEqual({ kind: undefined });
    expect(filterChange("job:directing")).toEqual({ job: "directing" });
    expect(filterChange("job:acting")).toEqual({ job: undefined });
    expect(filterChange("year:2019")).toEqual({ year: 2019 });
    expect(filterChange("all:1")).toEqual({ all: true });
  });
});

describe("the pill", () => {
  it("says every filter in force, and how many more past two", () => {
    expect(filterWords({})).toBe("All");
    expect(filterWords({ kind: "show", only: "held" })).toBe("Shows · Held");
    expect(filterWords({ kind: "show", only: "held", year: 2019 })).toBe("Shows + 2");
  });
});
