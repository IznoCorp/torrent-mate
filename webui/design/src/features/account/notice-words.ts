// An in-app notice, in words.
//
// TWO KINDS OF NOTICE, ONE LIST. An account's own notice (a sign-in, the engine's refused start) has a line of
// its own under `notices`. A machine's alert kept from its push (`system.*`: a full disk, a service down, a
// failed step or scheduled job) carries the push's code and parameters. AN EVENT is worded FROM THE PUSH'S OWN WORDS
// (`push.<code>`), the ones the device showed. A STATE (a disk full, a service down) is not: the push speaks in the
// present as it rings, and the notice is read long after, so it has a line of its own in the past (`notices.<code>`).
import i18next from "i18next";
import type { components } from "../../contract/types";

type Notice = Pick<components["schemas"]["Notice"], "code" | "params">;

/** The parameter that names a scheduled job by its id: worded from the push catalogue's `jobs`. */
const JOB = "job";

/**
 * The push words a code is said with: its own, else its type's (a variant the catalogue does not word).
 *
 * @param code The push code.
 * @returns The catalogue path holding a title and a body, or null when neither level words it.
 */
function pushPath(code: string): string | null {
  const parts = code.split(".");
  const levels = parts.length === 3 ? [code, parts.slice(0, 2).join(".")] : [code];
  return levels.map((level) => `push.${level}`).find((path) => i18next.exists(`${path}.body`)) ?? null;
}

/**
 * One notice, as its row says it.
 *
 * @param notice The notice.
 * @returns Its line: the notice's own words, else its push's title and body, else the catalogue's generic line.
 */
export function noticeInWords(notice: Notice): string {
  // A code the catalogue words as a LINE: a node that only groups variants (`notices.system`) is no line, and a code
  // that has both carries its own as `line`.
  const own = [`notices.${notice.code}`, `notices.${notice.code}.line`].find(
    (path) => i18next.exists(path) && typeof i18next.t(path, { returnObjects: true }) === "string",
  );
  if (own !== undefined) return i18next.t(own, notice.params);
  const path = pushPath(notice.code);
  if (path === null) return i18next.t("push.generic.body");
  const job = notice.params[JOB];
  const params = job === undefined
    ? notice.params
    : { ...notice.params, [JOB]: i18next.t(`push.jobs.${job}`, { defaultValue: job }) };
  return i18next.t("screens.accountPage.sessions.notices.pushLine", {
    title: i18next.t(`${path}.title`, params),
    body: i18next.t(`${path}.body`, params),
  });
}
