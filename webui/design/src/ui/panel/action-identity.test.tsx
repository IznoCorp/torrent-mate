// A panel's action button is the button of ITS verb: re-produced with another act at the same place, the panel
// draws another button, never the pressed one under a new verb.
//
// WHAT MAKES THIS NON-VACUOUS. The buttons were keyed by their index. Pressing the commit button on a list
// setting's new row blurs the field, whose native `change` files the value and re-produces the panel without
// that button: the cancel button took its place AND its DOM node, and the click that followed the press
// cancelled the edit it had just filed (journeys of 2026-12-25, settings). There is no DOM in this suite: the
// assertion reads the keys React reconciles by, which are what decides whether the node is kept.
import type { ReactElement } from "react";
import { describe, expect, it, vi } from "vitest";
import "./index";
import { rendererFor, type Action } from "./contract";

vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  heldRights: () => ({ holds: () => true }),
}));
vi.mock("../../lib/store-access", () => ({ store: { read: () => ({ state: {} }) }, useUiState: () => ({}) }));
vi.mock("../../lib/engine-drawing", () => ({ posterArtwork: () => ({}), useEngineDrawing: () => ({ icons: {} }) }));

const COMMIT: Action = { text: "commit", target: { commitsetting: "library:library.video.rejected_codecs" } };
const CANCEL: Action = { text: "cancel", target: { cancelsetting: "library:library.video.rejected_codecs" } };

/** The keys of the buttons an actions block draws, in order. */
function keysOf(actions: (Action | null)[]): (string | null)[] {
  const block = rendererFor("actions")!({ type: "actions", actions } as never) as ReactElement<{ block: unknown }>;
  const drawn = (block.type as (props: { block: unknown }) => ReactElement<{ children: ReactElement[] }>)(block.props);
  return drawn.props.children.map((child) => child.key);
}

describe("a panel's action buttons across a re-production", () => {
  it("never hands the place of the commit button to the cancel button as the same node", () => {
    const [pressed] = keysOf([null, COMMIT, null]);
    const [after] = keysOf([null, null, CANCEL]);

    expect(after).not.toBe(pressed);
  });

  it("keeps a button whose verb and place did not move", () => {
    expect(keysOf([null, COMMIT, CANCEL])[0]).toBe(keysOf([null, COMMIT, null])[0]);
  });

  it("draws another button for an act renewed at the same place, under the same verb", () => {
    expect(keysOf([{ ...COMMIT, renewal: 1 }])[0]).not.toBe(keysOf([{ ...COMMIT, renewal: 0 }])[0]);
    expect(keysOf([{ ...COMMIT, renewal: 1 }])[0]).toBe(keysOf([{ ...COMMIT, renewal: 1 }])[0]);
  });

  it("gives two acts of one verb their own buttons", () => {
    const keys = keysOf([{ text: "a", target: { go: "x" } }, { text: "b", target: { go: "y" } }]);

    expect(new Set(keys).size).toBe(2);
  });
});

// « Valider » on a setting's panel (the operator, preprod, 2026-12-26): the press blurred the field, whose native
// `change` re-produced the panel under the finger before the click.
describe("a panel's action that keeps the focus", () => {
  /** The button an action draws. */
  function buttonOf(action: Action): ReactElement<{ onMouseDown?: (event: { preventDefault: () => void }) => void }> {
    const block = rendererFor("actions")!({ type: "actions", actions: [action] } as never) as ReactElement<{ block: unknown }>;
    const drawn = (block.type as (props: { block: unknown }) => ReactElement<{ children: ReactElement[] }>)(block.props);
    const [child] = drawn.props.children;
    return (child.type as (props: unknown) => ReactElement)(child.props) as never;
  }

  it("prevents the press's default, so the field typed in is not blurred before the click", () => {
    const prevented = vi.fn();

    buttonOf({ ...COMMIT, keepsFocus: true }).props.onMouseDown?.({ preventDefault: prevented });

    expect(prevented).toHaveBeenCalledTimes(1);
  });

  it("leaves every other action its press", () => {
    expect(buttonOf(COMMIT).props.onMouseDown).toBeUndefined();
  });
});
