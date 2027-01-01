// A ROW OF AN INDEX BESIDE ITS SECTION: marked, and said to a screen reader; its sentence keeps its own weight.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { topicRow } from "./variants";
import { TopicRow } from "./topic-row";

const row = (props: { pane?: boolean; current?: boolean }): string =>
  renderToStaticMarkup(createElement(TopicRow, { title: "T", target: { "data-topic": "t" }, ...props }));

describe("a topic row", () => {
  it("says it is the one shown, beside its section alone", () => {
    expect(row({ pane: true, current: true })).toContain('aria-current="true"');
    expect(row({ pane: true })).not.toContain("aria-current");
    expect(row({ current: true })).not.toContain("aria-current");
  });

  it("keeps its sentence unweighted where the row is marked", () => {
    expect(topicRow({ place: "current" })).toContain("[&_.rs]:font-normal");
  });
});
