// The offline shell (L11, MODEL.md § 2 Part 13).
//
// WHAT IT CACHES: the shell — the document, the bundles, the icons — and
// NOTHING under `/api/` or the event stream. Server state belongs in the query
// cache and in the relay, and a worker that answered `/api/` from disk would
// make an interface say things the operator's machine had stopped saying, which
// is §8 of the constitution read from the wrong end.
//
// WHAT REPLACED « THE WORKER CACHES NOTHING ». That was a real decision with a
// real reason — a caching worker would serve yesterday's prototype to someone
// judging today's design, the one failure a design reference cannot afford. It
// is not overturned by ignoring it. It is overturned by removing the failure it
// names: a navigation goes to the NETWORK first and falls back to the cache, so
// a reachable host always serves what it has now; and the update discipline
// (`app/worker-registration.ts`) compares the served build against the built
// one and reloads once when they differ.
//
// THE PRECACHE HAPPENS IN TWO MOMENTS, AND THAT IS FORCED BY THE HOST.
//
// `cache.addAll` is ATOMIC: one refusal and nothing is cached at all. And the
// only document a phone can reach on the design host before signing in is the
// LOGIN GATE — which is exactly where a worker has to install, since a browser
// reads the manifest of the page in front of it and never one waiting behind a
// cookie. From there `/vite/*` answers 401: the bundles are the prototype, and
// the prototype is what the password protects.
//
// So an install that REQUIRED anything would fail on the gate, every time, and
// no worker would ever exist. Measured, not reasoned, and the measurement is
// worth writing down because it defeats the obvious design: on the design host
// `/` itself answers **401** before sign-in — the login page is served WITH that
// status — so even the document cannot be required. Making the document the one
// required entry was tried and produced exactly one symptom: « the service
// worker never became ready », with a 401 in the console and no registration
// left behind.
//
//   AT INSTALL — everything is ATTEMPTED and nothing is required. On the gate
//       that caches the manifest, the icons and the offline notice, and no more.
//   ONCE THE APPLICATION IS RUNNING — it asks for the shell to be completed
//       (`cache-shell`). That is the first moment the document and the bundles
//       are reachable, by definition: the page is running FROM them.
//
// What guarantees the shell is whole is therefore a RULE and not an install:
// R105 reads the cache after boot and refuses a shell with no bundle in it. And
// the application asks on EVERY boot, so a completion that failed once repairs
// itself the next time the operator opens the application.
//
// THIS FILE IS A SOURCE, NOT THE SERVED FILE. The build writes `dist/sw.js`,
// substituting the four placeholders below with what it actually emitted —
// the bundle names carry content hashes and cannot be written here by hand.

const BUILD = "__BUILD__";
const SHELL = __SHELL__;
const EXTRAS = __EXTRAS__;
// The words of a push, from the `push` namespace of `fr.json` and `en.json`, by
// language — the build writes them here. The wire carries a CODE, its
// parameters and the recipient's language, never a sentence.
const PUSH_TEXTS = __PUSH_TEXTS__;
// The language when the message names none the interface speaks (OPEN-2 B).
const PUSH_DEFAULT_LANGUAGE = "en";

// The cache's name carries the build, so a new build is a NEW cache and the old
// one is deleted on activation rather than merged into. A single cache reused
// across builds is how a shell ends up half one version and half another.
const CACHE = `tm-shell-${BUILD}`;

// The last resort, and it is not the shell: it says the prototype lives on a
// server and is not reachable. It is what a visitor who has never loaded the
// application sees offline — there is nothing cached for them yet, and a blank
// page would say nothing at all.
const OFFLINE = "/offline.html";

// Never cached, in any mode. The stream is a connection, not a document.
//
// `startsWith` AND NOT `===`. The relay's address is `/api/v1/events`
// (`mocks/stream.ts`), under the first clause; it was `/ws/events`, so an
// equality against `/ws` never fired — and it went
// unnoticed because a WebSocket handshake is not a `fetch` event and never
// reaches this handler at all. The clause was dead both ways while the file's
// headline promise read as enforced. It becomes live the day the stream is
// served as SSE, because an `EventSource` DOES come through here.
const NEVER = (url) => url.pathname.startsWith("/api/") || url.pathname.startsWith("/ws");

// V0'S WORKER, TAKEN OVER. v0 was installed on this very address and its worker
// answers every navigation from its own precache, so a phone that had it would
// stay on v0's page for good: this worker would install and wait for a
// `skip-waiting` v0's page never sends. A `workbox-precache*` cache is what v0's
// worker leaves and this one never makes. With one, this worker does not wait,
// deletes it, claims the open pages and reloads them once; without one, nothing
// here runs. One-off: it goes once the way back to v0 is given up.
const V0_CACHE_PREFIX = "workbox-precache";

async function cachesOfV0() {
  try {
    return (await caches.keys()).filter((name) => name.startsWith(V0_CACHE_PREFIX));
  } catch (refused) {
    return [];
  }
}

// The document is `SHELL[0]` by the build's own contract, and it is the entry a
// navigation falls back to. The rest of the shell is the bundles.
const DOCUMENT = SHELL[0];
const BUNDLES = SHELL.slice(1);

// PAST THE BROWSER'S OWN HTTP CACHE, whatever is not named by its content. v0's server dates its pages and says nothing
// of how long they hold, so a browser keeps one for a tenth of its age, days for a build of a month: the page this
// worker reloaded was then v0's again, over a server that answers none of its requests.
const FRESH = { cache: "reload" };
const afresh = (asset) => new Request(asset, FRESH);

self.addEventListener("install", (event) => {
  event.waitUntil((async () => {
    if ((await cachesOfV0()).length) self.skipWaiting();
    // A REFUSED CACHE API FAILS THE INSTALL, and the worker is then retried in
    // full every fifteen minutes — each attempt re-fetching the whole shell.
    // Where storage is denied or the quota is gone there is nothing to cache
    // and nothing to report; the worker still installs, and its fetch handler
    // still passes everything through to the network.
    let cache;
    try {
      cache = await caches.open(CACHE);
    } catch (refused) {
      return;
    }
    // ATTEMPTED, ALL OF IT. `allSettled` and not `all`, and not `addAll`: both
    // of those fail the install as a whole, and on the sign-in gate — the only
    // document a phone reaches before signing in, and therefore the only one a
    // worker can install from — the document and the bundles both answer 401.
    await Promise.allSettled(
      [afresh(DOCUMENT), ...BUNDLES, ...EXTRAS.map(afresh)].map((asset) => cache.add(asset)),
    );
  })());
});

/**
 * Completes the shell, and says how it went.
 *
 * Called by the running application, which is the first moment the bundles are
 * certainly reachable. It REPORTS rather than throwing into nothing: a shell
 * that silently failed to complete is a shell that works until the network goes.
 */
async function completeShell() {
  let cache;
  try {
    cache = await caches.open(CACHE);
  } catch (refused) {
    return { build: BUILD, missing: [...SHELL] };
  }
  const missing = [];
  for (const asset of [DOCUMENT, ...BUNDLES]) {
    try {
      await cache.add(asset === DOCUMENT ? afresh(asset) : asset);
    } catch (refused) {
      missing.push(asset);
    }
  }
  return { build: BUILD, missing };
}

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    for (const name of await caches.keys()) {
      // Only this application's caches, and only the builds that are not this
      // one: `caches` is shared per origin, and deleting by prefix rather than
      // by « everything but mine » is what keeps a neighbour's cache alive.
      if (name.startsWith("tm-shell-") && name !== CACHE) await caches.delete(name);
    }
    // Read here and not carried over from `install`: the browser may stop a
    // worker between the two, and the cache itself is what says v0 was there.
    const left = await cachesOfV0();
    for (const name of left) await caches.delete(name);
    await self.clients.claim();
    if (!left.length) return;
    // NOT AWAITED. A page's reload is a navigation this worker answers, and it is
    // held until activation ends: waiting for it here would be waiting on itself.
    // v0's page reloads itself on the swap too; this reload takes the place of
    // that one while it is still pending, so the page is reloaded once.
    for (const page of await self.clients.matchAll({ type: "window" })) {
      page.navigate(page.url).catch(() => undefined);
    }
  })());
});

// The page asks for the swap; the worker never takes it. That is what
// `registerType: 'prompt'` means, and it is the half a worker owns.
self.addEventListener("message", (event) => {
  if (event.data === "skip-waiting") {
    self.skipWaiting();
    return;
  }
  if (event.data === "cache-shell") {
    // The reply goes back down the port the caller opened, so a caller that
    // wants to know can wait and one that does not can ignore it. A rejection
    // here would be an unhandled one inside `waitUntil`, reported nowhere —
    // which is the silence this whole function exists to break.
    event.waitUntil(
      completeShell()
        .catch(() => ({ build: BUILD, missing: ["the shell could not be read"] }))
        .then((report) => event.ports[0]?.postMessage(report)),
    );
  }
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (NEVER(url) || url.origin !== self.location.origin) return;
  // ONLY GET IS ANSWERED FROM DISK. `Cache.match` returns nothing for a non-GET
  // request, so a POST already fell through to the network — but it fell
  // through from INSIDE `respondWith`, which turns any network error into this
  // worker's error rather than the page's. Mutations are the one thing that
  // must reach the page's own failure path untouched, because that is what
  // tells a refusal from an outage (`lib/query-client.ts`).
  if (event.request.method !== "GET") return;

  // A NAVIGATION GOES TO THE NETWORK FIRST. This is the line that keeps a
  // design host honest: whoever can reach the server sees today's prototype,
  // and the cache answers only when the network does not.
  if (event.request.mode === "navigate") {
    event.respondWith((async () => {
      try {
        return await fetch(event.request, FRESH);
      } catch (unreachable) {
        // `caches.match` WITH A CACHE NAME, never `caches.open`. `open` CREATES
        // the cache when it is absent — so a worker still controlling the page
        // after a sign-out re-made the shell cache on the next request, and the
        // teardown that had just deleted it looked like it had never run. The
        // scoped `match` reads without creating, and it is the same guarantee
        // `open(CACHE).match` gave: this build's cache and no other.
        const options = { cacheName: CACHE };
        return (await caches.match(DOCUMENT, options))
          || (await caches.match(OFFLINE, options))
          || Response.error();
      }
    })());
    return;
  }

  // EVERYTHING ELSE IS CACHE-FIRST, and it is safe precisely because the
  // bundles carry content hashes: a name that is in the cache is the same bytes
  // it has always been, so there is nothing to revalidate. A build that changes
  // them changes their names, and the new names miss and go to the network.
  event.respondWith((async () => {
    // SCOPED TO THIS BUILD'S CACHE, never the origin-wide `caches.match`. The
    // global form can answer from ANOTHER build's cache — a bundle whose name
    // happens to still be there — so a page could run half one build and half
    // another with nothing able to tell. It also silently rescued a shell that
    // was genuinely broken, which is worse than the breakage: it made the
    // defect unobservable.
    //
    // RANGE REQUESTS: `Cache.match` ignores `Range` entirely, so a ranged
    // request that hits a precached entry gets the whole 200 rather than a 206.
    // Nothing in the shell is range-requested today — the document, the
    // bundles, the icons — and this line is where that stops being true if
    // media ever enters it.
    const hit = await caches.match(event.request, { cacheName: CACHE });
    if (hit) return hit;
    try {
      return await fetch(event.request);
    } catch (unreachable) {
      return Response.error();
    }
  })());
});

// PUSH (fcm-push DESIGN § 3.5). A data-only FCM message arrives as
// `{ data: { code, params, link, tag, language, resent }, … }`; the words are looked
// up here, in the catalogue of the RECIPIENT ACCOUNT's language (FG-2 A) —
// English when the message names none the interface speaks.
//
// ALWAYS SHOWN. iOS revokes the permission of a web app whose push shows
// nothing, so a payload this worker cannot read, or a code `fr.json` does not
// word yet, shows the catalogue's GENERIC line — never silence, and never a
// sentence typed into this file.

// `tracker.ratio_low` → `PUSH_TEXTS.<language>.tracker.ratio_low`, when it
// holds a title and a body. A variant with no words of its own (a third part,
// `crossseed.failed.<reason>`) takes its type's line, where the type has one;
// anything else is that language's generic line.
const pushWords = (code, language) => {
  const texts = Object.prototype.hasOwnProperty.call(PUSH_TEXTS, language)
    ? PUSH_TEXTS[language]
    : PUSH_TEXTS[PUSH_DEFAULT_LANGUAGE];
  const entryAt = (parts) => {
    let node = texts;
    for (const part of parts) {
      node = node && typeof node === "object" ? node[part] : undefined;
    }
    return node && typeof node.title === "string" && typeof node.body === "string" ? node : null;
  };
  const parts = String(code || "").split(".");
  return entryAt(parts) || (parts.length === 3 && entryAt(parts.slice(0, 2))) || texts.generic;
};

// `{{name}}` filled from the parameters; a placeholder with no parameter stays
// visible rather than turning into « undefined ».
const fillParams = (text, params) =>
  String(text).replace(/\{\{(\w+)\}\}/g, (whole, name) =>
    Object.prototype.hasOwnProperty.call(params, name) ? String(params[name]) : whole);

// AN ID IS NAMED IN WORDS: a job, a step, a tracker and a service travel as the ids
// the engine knows them by (`search`, `dispatch`, `c411`, `supervisor`), several
// services joined by a comma. `names` holds what the screens call each, in the
// recipient's language. An id it does not know stays as it came.
const nameIds = (params, language) => {
  const texts = Object.prototype.hasOwnProperty.call(PUSH_TEXTS, language)
    ? PUSH_TEXTS[language]
    : PUSH_TEXTS[PUSH_DEFAULT_LANGUAGE];
  const named = { ...params };
  for (const [param, names] of Object.entries(texts.names || {})) {
    if (typeof params[param] !== "string") continue;
    named[param] = params[param]
      .split(", ")
      .map((id) => (Object.prototype.hasOwnProperty.call(names, id) && typeof names[id] === "string" ? names[id] : id))
      .join(", ");
  }
  return named;
};

// A same-origin PATH only; anything else (an absolute URL, `//host`, a
// backslash trick, garbage) opens the application's root.
const safeLink = (link) => {
  if (typeof link !== "string" || !link.startsWith("/") || link.startsWith("//") || link.includes("\\")) {
    return "/";
  }
  try {
    const url = new URL(link, self.location.origin);
    return url.origin === self.location.origin ? url.pathname + url.search + url.hash : "/";
  } catch {
    return "/";
  }
};

const composePush = (payload) => {
  const data = (payload && typeof payload === "object" && (payload.data || payload)) || {};
  let params = {};
  try {
    const parsed = typeof data.params === "string" ? JSON.parse(data.params) : data.params;
    if (parsed && typeof parsed === "object") params = parsed;
  } catch {
    params = {};
  }
  const words = pushWords(data.code, data.language);
  params = nameIds(params, data.language);
  const options = {
    body: fillParams(words.body, params),
    icon: "/pwa-192.png",
    badge: "/maskable-192.png",
    data: { link: safeLink(data.link) },
  };
  // `renotify` is only valid with a tag (the browser throws otherwise): a repeated
  // alert of one code replaces the one on screen and still rings. ONE THE SERVER MAY
  // ALREADY HAVE SENT (`resent`: its process died as it left) replaces it in silence.
  if (typeof data.tag === "string" && data.tag) {
    options.tag = data.tag;
    options.renotify = data.resent !== "true";
  }
  return { title: fillParams(words.title, params), options };
};

const readPayload = (data) => {
  if (!data) return null;
  try {
    return data.json();
  } catch {
    return null;
  }
};

self.addEventListener("push", (event) => {
  const { title, options } = composePush(readPayload(event.data));
  event.waitUntil(self.registration.showNotification(title, options));
});

// HOW LONG AN OPEN WINDOW HAS TO TAKE A TAP, and how long after it the answer may still travel: a page a phone froze
// needs a moment to wake, and nobody waits longer than this for a tap to do something.
const TAP_WAIT_MS = 2000;
const TAP_ANSWER_MS = 300;

// Hands a tap to an open window, which goes there by its own router and asks before it leaves what is not saved
// (`app/notification-tap.ts`). False when it says no, or nothing in time: an older page, a frozen one, the sign-in
// screen. A page that wakes after that time leaves the tap alone, so the two never both act.
const takenByPage = (client, id, link) =>
  new Promise((resolve) => {
    const { port1, port2 } = new MessageChannel();
    const late = setTimeout(() => resolve(false), TAP_WAIT_MS + TAP_ANSWER_MS);
    port1.onmessage = (said) => {
      clearTimeout(late);
      port1.close();
      resolve(said.data === true);
    };
    client.postMessage({ type: "notification-tap", id, link, until: Date.now() + TAP_WAIT_MS }, [port2]);
  });

// The click focuses a window of the application already open — which goes to the
// message's page, or is loaded there when it does not take the tap — or opens
// one there. `navigate()` rejects on a window this worker does not control: the
// link is never lost, a window is opened at it.
self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const link = safeLink(event.notification.data && event.notification.data.link);
  // ONE NOTIFICATION IS ONE TAP, however often the browser says it: known by its instant where the browser gives one.
  const { timestamp } = event.notification;
  const id = typeof timestamp === "number" ? `${timestamp} ${link}` : `${Date.now()} ${Math.random()}`;
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((windows) => {
      const open = windows.find((client) => new URL(client.url).origin === self.location.origin);
      if (!open) return self.clients.openWindow(link);
      return open
        .focus()
        .then(async (client) => {
          const window = client || open;
          if (!(await takenByPage(window, id, link).catch(() => false))) await window.navigate(link);
        })
        .catch(() => self.clients.openWindow(link));
    }),
  );
});
