// The mock layer's clock, and how long a run it launches lasts.

// The day the seeds were taken: every date-derived state — an episode that has aired, a follow's
// next search — is read against it.
const FROZEN_CLOCK = "2026-08-10";

/**
 * How long a detection run launched through the layer lasts, on a real clock.
 *
 * LONG ENOUGH FOR A PERSON TO WALK, and fixed: a run over before the finger that
 * launched it could reach another page would show « en cours » to nobody.
 */
export const DETECTION_MILLISECONDS = 8000;

/** Returns the instant the layer calls now. */
export function scenario(): { now: string } {
  return { now: FROZEN_CLOCK };
}
