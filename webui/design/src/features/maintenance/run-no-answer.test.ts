// A real maintenance run that got no answer from the network is not held, and it may have started all
// the same: the pipeline's reads are marked stale. A blank run, which moves nothing, marks nothing.
import { describe, expect, it, vi } from "vitest";

vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  send: vi.fn(async () => {
    throw new TypeError("Failed to fetch");
  }),
}));
vi.mock("../../lib/shell-doors", () => ({ toast: { show: vi.fn() }, panel: { redraw: vi.fn() }, dialog: undefined }));

import { sendRun } from "./action-verbs";

describe("a maintenance run with no answer from the network", () => {
  it("marks the pipeline's reads stale for a real run, and rethrows", async () => {
    const marked: unknown[] = [];
    const client = { invalidateQueries: async (filter: unknown) => void marked.push(filter) };

    await expect(sendRun(client as never, "library-clean", false)).rejects.toBeInstanceOf(TypeError);

    expect(marked).toEqual([
      { queryKey: ["/api/v1/pipeline/status"], refetchType: "none" },
      { queryKey: ["/api/v1/maintenance/locks"], refetchType: "none" },
    ]);
  });

  it("marks nothing for a blank run", async () => {
    const marked: unknown[] = [];
    const client = { invalidateQueries: async (filter: unknown) => void marked.push(filter) };

    await expect(sendRun(client as never, "library-clean", true)).rejects.toBeInstanceOf(TypeError);

    expect(marked).toEqual([]);
  });
});
