// Whether the person asked to sign out, from that tap until somebody signs in.
//
// A SESSION CLOSED ON PURPOSE IS NOT ONE THAT EXPIRED, and the server answers both the same way: a read asked before the
// sign-out and answered after it is refused, and the live connection is cut. Each said « Session expirée » over the
// page being left, and on the sign-in page (played on dev, 2026-12-29). Nothing refused between the two says so.

let closing = false;

/** Says that the person signs out: what is refused from here on is the end they asked for. */
export function beginSessionClosing(): void {
  closing = true;
}

/** Says that a session is open again, or that nobody left: a refusal means a session that ended by itself. */
export function endSessionClosing(): void {
  closing = false;
}

/**
 * Whether a refusal for want of a session is the sign-out the person asked for.
 *
 * @returns True from the sign-out to the next sign-in.
 */
export function sessionClosing(): boolean {
  return closing;
}
