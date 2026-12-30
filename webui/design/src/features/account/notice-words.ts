// An in-app notice, in words.
//
// TWO KINDS OF NOTICE, ONE LIST. An account's own notice (a sign-in, the engine's refused start) has a line of
// its own under `notices`. A machine's alert kept from its push (`system.*`: a full disk, a service down, a
// failed step or scheduled job) carries the push's code and parameters. AN EVENT is worded FROM THE PUSH'S OWN WORDS
// (`push.<code>`), the ones the device showed. A STATE (a disk full, a service down) is not: the push speaks in the
// present as it rings, and the notice is read long after, so it has a line of its own in the past (`notices.<code>`).
import i18next from "i18next";
import { PUSH_NAMES } from "../../../worker-source.mjs";
import type { components } from "../../contract/types";

type Notice = Pick<components["schemas"]["Notice"], "code" | "params">;

/**
 * A notice's parameters, each id said by the name the screens give it, as the worker says it in the push.
 *
 * @param params The parameters, as the notice carries them.
 * @returns Them; an id nothing names stays as it came.
 */
function named(params: Notice["params"]): Notice["params"] {
  const nameOf = (paths: readonly string[], id: string): string =>
    i18next.t(paths.map((path) => `${path}.${id}`), { defaultValue: id });
  return Object.fromEntries(Object.entries(params).map(([param, value]) => {
    const paths = PUSH_NAMES[param];
    return [param, paths === undefined ? value : value.split(", ").map((id) => nameOf(paths, id)).join(", ")];
  }));
}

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
  const params = named(notice.params);
  if (own !== undefined) return i18next.t(own, params);
  const path = pushPath(notice.code);
  if (path === null) return i18next.t("push.generic.body");
  return i18next.t("screens.accountPage.sessions.notices.pushLine", {
    title: i18next.t(`${path}.title`, params),
    body: i18next.t(`${path}.body`, params),
  });
}
