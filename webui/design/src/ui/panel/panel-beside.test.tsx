// BESIDE ITS LIST a panel draws last what is still being read: nothing that stands moves when it lands.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { PanelContent } from ".";
import type { PanelDescriptor } from "./contract";

const descriptor: PanelDescriptor = {
  title: "Invented Show",
  blocs: [{ type: "note", text: "first" }, { type: "note", text: "late", grows: true }, null, { type: "note", text: "after" }],
};
const order = (beside?: boolean) =>
  (renderToStaticMarkup(createElement(PanelContent, { descriptor, beside })).match(/first|late|after/g) ?? []).join(" ");

describe("what a panel draws late", () => {
  it("keeps the producer's order over the page", () => expect(order()).toBe("first late after"));
  it("comes last beside the list", () => expect(order(true)).toBe("first after late"));
});
