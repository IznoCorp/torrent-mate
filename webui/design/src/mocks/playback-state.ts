// What a test turns to reach a state of the playback reads no verb produces: Plex no longer heard, nothing playing, the remote on.

/** The states of « Lecture » a test or a capture asks for. */
export const playbackDials: { away: boolean; idle: boolean; remoteOn: boolean } = { away: false, idle: false, remoteOn: false };

/** Puts the dials back. */
export function resetPlaybackDials(): void {
  playbackDials.away = false;
  playbackDials.idle = false;
  playbackDials.remoteOn = false;
}
