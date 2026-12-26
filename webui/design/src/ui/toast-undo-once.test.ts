// « Annuler » undoes once: the second tap of a double tap met the fading message and ran the undo again, and the
// message then said « rien n'a été changé » over an undo that had worked (played on dev, 2026-12-26).
import { expect, it, vi } from "vitest";
import { undoOnce } from "./toast";

it("runs a message's undo the first time only, and another message's all the same", () => {
  const undo = vi.fn();
  const message = { message: "added", undo };
  undoOnce(message);
  undoOnce(message);
  expect(undo).toHaveBeenCalledTimes(1);
  const other = { message: "added", undo };
  undoOnce(other);
  expect(undo).toHaveBeenCalledTimes(2);
});
