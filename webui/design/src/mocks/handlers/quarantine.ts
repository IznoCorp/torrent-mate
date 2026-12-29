// The staging's quarantine: what « Abandonner » set aside, and its deletion for good.
import QUARANTINE from "../seeds/quarantine.json";
import { DELETE, GET, POST, route } from "./shared";
import { queueAct, waits } from "./queued-acts";
import { mockState } from "../state";
import { refused, type MockRoute } from "../router";
import type { components } from "../../contract/types";

/** What the layer keeps of an entry: whether its deletion waits is read off the queue. */
type Entry = Omit<components["schemas"]["QuarantinedEntry"], "deletionQueued">;
type Deletion = components["schemas"]["QuarantinedDeletion"];

const held = new WeakMap<ReturnType<typeof mockState>, Entry[]>();

/** What the quarantine holds in the layer's current state: a reset lays the seed again. */
function entries(): Entry[] {
  const state = mockState();
  let kept = held.get(state);
  if (kept === undefined) {
    kept = structuredClone(QUARANTINE) as Entry[];
    held.set(state, kept);
  }
  return kept;
}

/**
 * Lays entries in the quarantine, in place of the seed's, until the layer is next reset.
 *
 * @param laid The entries.
 */
export function poseQuarantine(laid: Entry[]): void {
  held.set(mockState(), laid);
}

/**
 * Keeps apart what a correction moved out of a library folder.
 *
 * @param entry What is kept.
 */
export function keepFormer(entry: Entry): void {
  held.set(mockState(), [...entries(), entry]);
}

/**
 * Deletes one entry, or keeps it and says why.
 *
 * @param asked The entry, as it was shown.
 * @returns What became of it.
 */
function deleteOne(asked: { id: string; state: string }): Deletion {
  const found = entries().find((one) => one.id === asked.id);
  if (found === undefined) return { id: asked.id, outcome: "gone", reason: null, act: null, refusal: null };
  const reason = found.state === asked.state ? found.kept : "changed";
  if (reason !== null) return { id: asked.id, outcome: "kept", reason, act: null, refusal: null };
  held.set(mockState(), entries().filter((one) => one !== found));
  return { id: asked.id, outcome: "deleted", reason: null, act: null, refusal: null };
}

/** Every route this subject answers. */
export function quarantineRoutes(): MockRoute[] {
  return [
    route("readQuarantine", GET, "/staging/quarantine", () => ({
      entries: [...entries()].sort((one, other) => other.sizeBytes - one.sizeBytes)
        .map((one) => ({ ...one, deletionQueued: waits("delete_quarantined", one.id) })),
    })),
    route("returnQuarantined", POST, "/staging/quarantine/return", (request) => {
      const { id, state } = request.body as { id: string; state: string };
      const found = entries().find((one) => one.id === id);
      if (found === undefined) return refused(404, "nothing of that name is kept", "media.not_found");
      if (!found.former) return refused(409, "no library folder is named for it", "quarantine.not_returnable");
      if (found.state !== state) return refused(409, "it is no longer what was shown", "library.folders_changed");
      // THE FORMER SHEET STAYS: it names a medium the folder is not any more.
      if (found.files > 1) held.set(mockState(), entries().map((one) => one === found ? { ...one, files: 1, state: `${state}-1` } : one));
      return {
        back: Array.from({ length: found.files - 1 }, (_, index) => `file-${index + 1}`),
        kept: [{ name: `${found.title}.nfo`, reason: "names_another" }],
      };
    }),
    route("deleteQuarantined", DELETE, "/staging/quarantine", (request) => {
      const asked = (request.body as { entries: { id: string; state: string }[] }).entries;
      const running = () => mockState().pipelineSince !== null;
      return {
        entries: asked.map((one): Deletion => {
          const found = entries().find((entry) => entry.id === one.id);
          if (!running() || found === undefined || found.kept !== null) return deleteOne(one);
          const act = queueAct({
            verb: "delete_quarantined", title: found.title, subject: one.id, waitReason: "behind_run", held: running,
            // JUDGED AGAIN AT ITS TURN: what a torrent took meanwhile stays.
            run: () => {
              const { outcome, reason } = deleteOne(one);
              return outcome === "kept" ? { outcome, reason } : outcome === "gone" ? { reason: "media.not_found" } : {};
            },
          });
          return { id: one.id, outcome: "queued", reason: null, act, refusal: null };
        }),
      };
    }),
  ];
}
