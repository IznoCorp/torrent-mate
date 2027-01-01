// A confirmation that was reading says what it learnt in its own place, and never over another one, nor once closed.
import { beforeEach, describe, expect, it, vi } from "vitest";

const seen = vi.hoisted(() => ({ state: {} as Record<string, unknown> }));
vi.mock("react-dom", () => ({ flushSync: (run: () => void) => run() }));
vi.mock("../lib/store-access", () => ({
  store: { read: () => ({ state: seen.state }), write: (moved: object) => void Object.assign(seen.state, moved) },
}));
vi.mock("./layers", () => ({ registerLayer: () => undefined, unwindLayer: () => undefined }));

const doors = await import("../lib/shell-doors");
const { installDialogHost } = await import("./dialog-host");
doors.fillBridgeDoor({ pushLayer: () => undefined } as never);
installDialogHost();

const reading = { heading: "Follow", body: [], actions: [] };
const learnt = { heading: "Follow", body: [], actions: [] };

describe("a confirmation replaced", () => {
  beforeEach(() => { seen.state = {}; });

  it("takes the next one while it is the one on screen", () => {
    doors.dialog?.open(reading);
    expect(doors.dialog?.replace(reading, learnt)).toBe(true);
    expect(seen.state.dialogDescriptor).toBe(learnt);
  });

  it("is left alone once closed", () => {
    doors.dialog?.open(reading);
    doors.dialog?.close(true);
    expect(doors.dialog?.replace(reading, learnt)).toBe(false);
    expect(seen.state.dialogDescriptor).not.toBe(learnt);
  });

  it("is never put over another one", () => {
    const other = { heading: "Delete", body: [], actions: [] };
    doors.dialog?.open(other);
    expect(doors.dialog?.replace(reading, learnt)).toBe(false);
    expect(seen.state.dialogDescriptor).toBe(other);
  });
});
