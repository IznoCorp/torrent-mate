// The televisions of the remote as the layer holds them, and the dials that reach the states no verb produces.
import SEED from "./seeds/remote.json" with { type: "json" };
import type { components } from "../contract/types";

type Schemas = components["schemas"];

/** One television's state, mutable. */
export type Television = {
  device: Schemas["PlaybackDevice"];
  controls: Schemas["RemoteVerb"][];
  audio: Schemas["RemoteTrack"][];
  subtitles: Schemas["RemoteTrack"][];
  volume?: number;
  /** What it plays; the answer says `played` beside `now`. */
  now?: Schemas["RemoteNow"] & { played?: Schemas["MediumPlayed"] };
  queue?: Schemas["RemoteQueueItem"][];
  /** What `stopAfter` holds aside. */
  held?: Schemas["RemoteQueueItem"][];
  version: number;
  shuffled: boolean;
  chapters: Schemas["RemoteChapter"][];
  markers: Schemas["RemoteMarker"][];
  lastAct?: { verb: Schemas["RemoteVerb"]; at: number; mine: boolean };
  /** Known, but not answering now. */
  seen?: boolean;
  /** When `now`'s place was true, milliseconds. */
  at: number;
};

/** What a test or a capture asks of the remote. */
export const remoteDials = {
  /** The switch is off: nothing is listed, every act is refused. */
  off: false,
  /** No television ever took commands here, and none is listed. */
  never: false,
  /** The first television's application is too old. */
  /** The first television is off. */
  silent: false,
  /** Commands are refused by the television. */
  refuses: false,
  /** Commands are not answered. */
  unanswered: false,
  /** Commands are taken and nothing changes. */
  mute: false,
  /** Another phone acted first: every command is refused as moved. */
  moved: false,
  /** A start is taken and never made. */
  stuck: false,
  /** The server does not stop the playback that was moved. */
  both: false,
};

const fresh = (): Television[] => (structuredClone(SEED.televisions) as unknown as Omit<Television, "version" | "shuffled" | "at">[])
  .map((one) => ({ ...one, version: 1, shuffled: false, at: Date.now() }));

/** The televisions now. */
export const televisions = { held: fresh() };

/** Puts the televisions and the dials back. */
export function resetRemoteMock(): void {
  televisions.held = fresh();
  for (const name of Object.keys(remoteDials) as (keyof typeof remoteDials)[]) remoteDials[name] = false;
}
