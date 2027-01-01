// A real maintenance run that got no answer from the network is not held, and it may have started all
// the same: the pipeline's reads are marked stale. A blank run, which moves nothing, marks nothing.
import { beforeEach, describe, expect, it, vi } from "vitest";

const failure = vi.hoisted(() => ({ value: undefined as unknown }));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  send: vi.fn(async () => {
    throw failure.value;
  }),
}));
vi.mock("../../lib/shell-doors", () => ({ toast: { show: vi.fn() }, panel: { redraw: vi.fn() }, dialog: undefined }));

import { sendRun } from "./action-verbs";

describe("a maintenance run with no answer from the network", () => {
  beforeEach(() => {
    failure.value = new TypeError("Failed to fetch");
  });

  it("marks the pipeline's reads stale for a real run, and rethrows", async () => {
    const marked: unknown[] = [];
    const client = { invalidateQueries: async (filter: unknown) => void marked.push(filter), setQueryData: () => undefined };

    await expect(sendRun(client as never, "library-clean", false)).rejects.toBeInstanceOf(TypeError);

    expect(marked).toEqual([
      { queryKey: ["/api/v1/pipeline/status"], refetchType: "none" },
      { queryKey: ["/api/v1/maintenance/locks"], refetchType: "none" },
    ]);
  });

  it("marks nothing for a blank run", async () => {
    const marked: unknown[] = [];
    const client = { invalidateQueries: async (filter: unknown) => void marked.push(filter), setQueryData: () => undefined };

    await expect(sendRun(client as never, "library-clean", true)).rejects.toBeInstanceOf(TypeError);

    expect(marked).toEqual([]);
  });
});

describe("a maintenance run the server refused", () => {
  it.each([409, 422, 500, 503])("marks nothing stale on a %i answer, and rethrows it as it came", async (status) => {
    failure.value = { status, title: "refused" };
    const marked: unknown[] = [];
    const client = { invalidateQueries: async (filter: unknown) => void marked.push(filter), setQueryData: () => undefined };

    await expect(sendRun(client as never, "library-clean", false)).rejects.toBe(failure.value);

    // AN ANSWER SAYS THE RUN DID NOT START: it is not the « no answer » case, and nothing is guessed stale.
    expect(marked).toEqual([]);
  });
});
