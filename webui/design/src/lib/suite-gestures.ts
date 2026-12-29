// EACH TEST OF THE UNIT SUITE STARTS FROM REST: no gesture of the test before it is still settling.
//
// Loaded before every test file (`test.setupFiles` in `vite.config.mjs`). Two tests ask the same act one after the
// other, within the moment an act answered refuses a second tap; a person never does.
import { beforeEach } from "vitest";

import { forgetGestures } from "./one-gesture";

beforeEach(forgetGestures);
