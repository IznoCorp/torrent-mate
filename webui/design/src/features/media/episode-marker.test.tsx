// An episode's row wears the marker the legend above it says the state with.
//
// WHAT MAKES THIS NON-VACUOUS. « Hors médiathèque » was a dashed ghost in the legend and a solid grey dot on the rows:
// the classes the two factories draw are compared, per state, so a tone given to one alone fails its state.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import "../../lib/unit-words";
import { EPISODE_ORDER, EpisodeLegend } from "./episode-legend";
import { EpisodeRow } from "./episode-row";

describe("an episode's marker", () => {
  it.each(EPISODE_ORDER)("is the legend's: %s", (state) => {
    const legend = renderToStaticMarkup(<EpisodeLegend present={new Set([state])} />);
    const row = renderToStaticMarkup(<EpisodeRow episode={{ number: 1, title: "One", airDate: null } as never} state={state} />);
    const dot = /<span class="([^"]*)" data-part="status-dot"/.exec(row)?.[1] ?? "";
    const tone = /data-tone="([^"]*)"/.exec(legend)?.[1] ?? "none";

    expect(dot.split(" ")).toContain(tone);
    // THE GHOST IS DRAWN THE SAME WAY on both, whatever each calls it.
    expect(dot.includes("dashed")).toBe(legend.includes("dashed"));
  });
});
