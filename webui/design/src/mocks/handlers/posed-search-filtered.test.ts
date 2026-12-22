// A follow posed as « releases exist, none passes the profile » serves no retained candidate on its releases screen.
//
// THE SERVER STORES NONE FOR IT (`_search_pass.py`: an `all_filtered` verdict ranks nothing, so no candidate row is
// written), and the screen's list is those rows: « 1 candidat retenu » beside a card that says none passes the profile
// contradicts the card, and was the posed layer's fault — the seed lists a release by the title it names.
import { describe, expect, it } from "vitest";
import { resetMockState } from "../state";
import { releasesFor } from "./releases-of";
import { poseSearchFiltered } from "./posed-search-filtered";

const TITLE = "Spider-Man : Brand New Day";

describe("the releases of a follow posed as all rejected by the profile", () => {
  it("lists none, where the seed names a release of that title", () => {
    resetMockState();
    expect(releasesFor(TITLE).length).toBeGreaterThan(0);

    poseSearchFiltered(TITLE, 4);
    expect(releasesFor(TITLE)).toEqual([]);
  });

  it("lists them again once the layer is reset, and for a title not posed", () => {
    resetMockState();
    poseSearchFiltered(TITLE, 4);
    expect(releasesFor("Wicker").length).toBeGreaterThan(0);

    resetMockState();
    expect(releasesFor(TITLE).length).toBeGreaterThan(0);
  });
});
