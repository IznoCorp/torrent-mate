// The playback's live rules: which events refresh which of its reads.
import type { LiveRule } from "../../lib/live-rule";
import { MEDIUM_VIEWINGS_KEY, PLAYBACK_NOW_KEY, REMOTE_KEY, VIEWINGS_KEY } from "../../lib/query-keys";

/** Every rule this feature contributes to the relay. */
export const playbackLiveRules: readonly LiveRule[] = [
  {
    types: ["PlaybackChanged"],
    keys: [PLAYBACK_NOW_KEY],
    because: "something started, paused, moved or stopped on the Plex server",
  },
  {
    types: ["RemoteMoved"],
    keys: [REMOTE_KEY],
    because: "a device was listed or went, what one plays moved, a command was taken, or a queue changed",
  },
  {
    types: ["ViewingRecorded"],
    keys: [VIEWINGS_KEY, MEDIUM_VIEWINGS_KEY],
    because: "a viewing was written: the history, its filters and who saw the medium",
  },
];
