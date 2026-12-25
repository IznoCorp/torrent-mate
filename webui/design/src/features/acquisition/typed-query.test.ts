// What the « + » search field keeps when the address answers late (row 1001: « star » came out « sar » on a slow device).
//
// WHAT MAKES THIS NON-VACUOUS. The first case is the sequence the harness rule `typing_writes_nothing.py` met at
// CPU throttling x14: two keystrokes before the router answers the first. A reading of every changed address as a
// change from elsewhere (the code before the fix) leaves the field at « st » and fails it; the cases after it hold
// that a change from elsewhere still reaches the field.
import { describe, expect, it } from "vitest";
import { hearQuery, openTypedQuery, typeInto } from "./typed-query";

describe("the answers of the address to what the field wrote", () => {
  it("leaves the field alone when the answer to an earlier keystroke arrives after a later one", () => {
    let state = openTypedQuery("");
    state = typeInto(state, "s");
    state = typeInto(state, "st");
    state = typeInto(state, "sta");
    // The router answers the first three keystrokes one by one, after the typist is done.
    state = hearQuery(state, "s");
    expect(state.typed).toBe("sta");
    state = hearQuery(state, "st");
    expect(state.typed).toBe("sta");
    state = hearQuery(state, "sta");
    expect(state.typed).toBe("sta");
    state = typeInto(state, "star");
    state = hearQuery(state, "star");
    expect(state.typed).toBe("star");
    expect(state.wrote).toEqual([]);
  });

  it("leaves the field alone when the router skips the answers in between", () => {
    let state = openTypedQuery("");
    state = typeInto(typeInto(typeInto(state, "s"), "st"), "sta");
    state = hearQuery(state, "sta");
    expect(state.typed).toBe("sta");
    expect(state.wrote).toEqual([]);
    // Nothing is owed any more: a later change from elsewhere is read as one.
    expect(hearQuery(state, "st").typed).toBe("st");
  });

  it("drops the writes older than the answer it hears: they are not answered later", () => {
    let state = typeInto(typeInto(typeInto(openTypedQuery(""), "s"), "st"), "sta");
    state = hearQuery(state, "st");
    expect(state.wrote).toEqual(["sta"]);
    // « s » was passed over by the router, so an address that reads « s » now comes from elsewhere.
    expect(hearQuery(state, "s").typed).toBe("s");
  });

  it("owes nothing once the address has caught up with the field, whatever stayed in the list", () => {
    // Typed « st », « sta », then back to « st »: the router answers the first « st » only.
    let state = typeInto(typeInto(typeInto(openTypedQuery(""), "st"), "sta"), "st");
    state = hearQuery(state, "st");
    expect(state.wrote).toEqual([]);
    expect(hearQuery(state, "sta").typed).toBe("sta");
  });

  it("answers an address that repeats what it already heard with the same state", () => {
    const state = typeInto(openTypedQuery("dune"), "dunes");
    expect(hearQuery(state, "dune")).toBe(state);
  });
});

describe("a change of the address from elsewhere", () => {
  it("reaches the field, a suggestion for instance", () => {
    const state = hearQuery(openTypedQuery(""), "dune");
    expect(state.typed).toBe("dune");
    expect(state.heard).toBe("dune");
  });

  it("reaches the field over what the field wrote and was not answered yet, and forgets those writes", () => {
    let state = openTypedQuery("");
    state = typeInto(typeInto(state, "s"), "st");
    state = hearQuery(state, "dune");
    expect(state.typed).toBe("dune");
    expect(state.wrote).toEqual([]);
  });

  it("clears the field when the address is emptied from elsewhere", () => {
    const state = hearQuery(openTypedQuery("dune"), "");
    expect(state.typed).toBe("");
  });

  it("follows the address opened with a query", () => {
    expect(openTypedQuery("dune")).toEqual({ typed: "dune", heard: "dune", wrote: [] });
  });
});
