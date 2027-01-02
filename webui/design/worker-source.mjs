// The served `sw.js` from its source (fcm-push DESIGN § 3.5): the build's four
// values written over the four placeholders, and a refusal when one survives.
// Pure — no file is read here — so the suite proves the refusal the build relies
// on; `vite.config.mjs` reads the files and calls it.

export const PLACEHOLDERS = ["__BUILD__", "__SHELL__", "__EXTRAS__", "__PUSH_TEXTS__"];

// THE PARAMETERS THAT ARE AN ID, each with the catalogue nodes whose names the screens
// show for it, the first that knows it wins. A push and the
// System page then give one thing one name.
// `features/account/notice-words.ts` reads this same table, for the notice kept of a push.
export const PUSH_NAMES = {
  job: ["screens.system.job"],
  step: ["screens.run.step"],
  tracker: ["settings.subjects"],
  service: ["screens.system.service", "screens.system.dependency", "settings.subjects"],
  // The first things of the morning's grouped push: titles, among which an id may stand.
  names: ["screens.system.job", "screens.run.step", "screens.system.service", "screens.system.dependency", "settings.subjects"],
};

// One node of a catalogue, by its dotted path; an empty one where it holds none.
const nodeAt = (catalogue, path) => path.split(".").reduce((node, part) => node?.[part], catalogue) ?? {};

// The `push` namespace of one catalogue, and the names of the ids a push carries (`names`):
// a push is worded on the device from the same catalogue as every other string. Its GENERIC line is required — the worker
// shows it for any code it cannot word, and a worker with nothing to show would
// break iOS's rule that every push shows a notification.
export function pushTexts(catalogue, name = "fr.json") {
  const push = catalogue?.push;
  if (!push || typeof push.generic?.title !== "string" || typeof push.generic?.body !== "string") {
    throw new Error(`build-worker: ${name} holds no push.generic title and body`);
  }
  const names = Object.fromEntries(
    Object.entries(PUSH_NAMES).map(([param, paths]) => [
      param, Object.assign({}, ...paths.toReversed().map((path) => nodeAt(catalogue, path))),
    ]),
  );
  return { ...push, names };
}

// The `push` namespace of every catalogue, by language: a push is worded in the
// RECIPIENT ACCOUNT's language, which the message names (FG-2 A).
export function pushCatalogues({ fr, en }) {
  return { fr: pushTexts(fr, "fr.json"), en: pushTexts(en, "en.json") };
}

// A module of Firebase, or of what only Firebase brings.
const PUSH_SDK = /[\\/]node_modules[\\/](firebase|@firebase|idb)[\\/]/;

// WHAT THE WORKER PRECACHES: every script and stylesheet the build emitted, save the chunks of
// Firebase. They belong to the device that turns notifications on, never to every install
// (fcm-push DESIGN § 2.2's K5 note). They are lazy, so the build STOPS when an entry reaches one
// by a static import: leaving it out of the precache would then break the application offline.
export function shellBundles(bundle) {
  const chunks = Object.values(bundle).filter((one) => one.type === "chunk");
  const lazy = new Set(
    chunks.filter((one) => one.moduleIds.some((id) => PUSH_SDK.test(id))).map((one) => one.fileName),
  );
  const reached = chunks.filter((one) => one.isEntry).map((one) => one.fileName);
  for (const fileName of reached) {
    if (lazy.has(fileName)) {
      throw new Error(`build-worker: the application loads ${fileName}, a Firebase chunk, before a device asks`);
    }
    for (const imported of bundle[fileName]?.imports ?? []) {
      if (!reached.includes(imported)) reached.push(imported);
    }
  }
  return Object.keys(bundle)
    .filter((name) => (name.endsWith(".js") || name.endsWith(".css")) && !lazy.has(name))
    .sort()
    .map((name) => `/${name}`);
}

// Each value is written through a replacer FUNCTION: a replacement STRING reads `$&`,
// `$'`, `` $` `` and `$$` as patterns, and a push text of `fr.json` may hold them.
export function substituteWorker(source, { build, shell, extras, push }) {
  const worker = source
    .replace("__BUILD__", () => build)
    .replace("__SHELL__", () => JSON.stringify(shell))
    .replace("__EXTRAS__", () => JSON.stringify(extras))
    .replace("__PUSH_TEXTS__", () => JSON.stringify(push));
  if (PLACEHOLDERS.some((placeholder) => worker.includes(placeholder))) {
    throw new Error("build-worker: a placeholder survived substitution");
  }
  return worker;
}
