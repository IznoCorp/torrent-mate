// The follows are read once where a server answers, and in both worlds on the mocks alone.
import { expect, it, vi } from "vitest";

vi.mock("../../lib/store-access", () => ({ store: { read: () => ({ state: { scen: "" } }) }, useUiState: () => ({ scen: "" }), useStoreContent: () => "" }));

import { followWorlds } from "./queries";

it.each([
  ["the application on its server", false, false, [""]],
  ["the design host", true, true, [""]],
  ["the interface on its mocks", false, true, ["", "loaded"]],
] as const)("%s", (_build, designHost, mocksBuiltIn, worlds) => {
  expect(followWorlds(designHost, mocksBuiltIn)).toEqual(worlds);
});
