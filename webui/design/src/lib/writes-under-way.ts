// How many writes have left this page and are not answered yet.
//
// ONE COUNT AT THE ONE PLACE A WRITE LEAVES (`query-client.ts`), so an act that draws no hold of its own is counted as
// one that does. A write KEPT for later is not here: it is on the device, and a page loaded again sends it.

let out = 0;

/**
 * Runs one write, counted from its departure to its answer, whatever it came to.
 *
 * @param write The write itself.
 * @returns What it answered.
 * @throws What it raised, once it is counted out.
 */
export async function duringWrite<Answer>(write: () => Promise<Answer>): Promise<Answer> {
  out += 1;
  try {
    return await write();
  } finally {
    out -= 1;
  }
}

/** Whether a write left this page and is not answered yet. */
export function writeUnderWay(): boolean {
  return out > 0;
}
