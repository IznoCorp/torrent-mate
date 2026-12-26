// The selector's pill names the filtered tracker the roster's way (« C411 »), never by its key (« c411 »):
// one tracker, one writing on the Trackers screen (preprod reading, 2026-12-25).
import { expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";

vi.mock("../../lib/store-access", () => ({ useUiState: () => ({ trackersFilter: "c411" }) }));
vi.mock("./queries", () => ({ useDownloads: () => ({ data: { downloads: [] } }) }));

import { TrackerSelector } from "./tracker-selector";

it("names the filtered tracker as the roster does", () => {
  const drawn = renderToStaticMarkup(<TrackerSelector />);
  expect(drawn).toContain("C411");
  expect(drawn).not.toContain(">c411<");
});
