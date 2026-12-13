import { describe, expect, it } from "vitest";
import { readsTheMocksSample } from "./mock-sample";

describe("what reads the mocks' sample", () => {
  it("is the maquette: mocks built in, not the design host", () => {
    expect(readsTheMocksSample(true, false)).toBe(true);
  });

  it("is not the design host, which builds the mocks in and reads v1", () => {
    expect(readsTheMocksSample(true, true)).toBe(false);
  });

  it("is not the app, which holds no mock layer", () => {
    expect(readsTheMocksSample(false, false)).toBe(false);
  });
});
