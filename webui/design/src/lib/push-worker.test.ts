// The worker's push handling (fcm-push DESIGN § 3.5), run for real: the SOURCE `sw.js`,
// substituted the way the build does, evaluated against a fake `self`.
//
// WHAT MAKES THIS NON-VACUOUS. The words are asserted against the catalogue's own generic
// line and a code worded for the test, the parameters are filled from a payload whose
// `params` arrive JSON-encoded as FCM requires, and every hostile link is asserted to open
// the root — so a worker that echoed the wire, skipped the lookup or trusted the link fails.
import { describe, expect, it, vi } from "vitest";
import catalogue from "../i18n/en.json";
import french from "../i18n/fr.json";
import workerSource from "../../sw.js?raw";
import { PLACEHOLDERS, pushCatalogues, pushTexts, substituteWorker } from "../../worker-source.mjs";

const ORIGIN = "https://tm.example";
type Listener = (event: unknown) => void;

// THE WORDS PER LANGUAGE, as the build writes them (`pushCatalogues`): English with a code
// worded for the test, French as its catalogue holds it.
const TEST_TEXTS = {
  ...pushTexts(catalogue),
  tracker: { ratio_low: { title: "Low ratio on {{tracker}}", body: "{{ratio}} under {{threshold}} ({{missing}})" } },
};
const CATALOGUES = { fr: pushTexts(french), en: TEST_TEXTS };

function bootWorker(push: Record<string, unknown> = CATALOGUES) {
  const listeners: Record<string, Listener> = {};
  const shown: Array<{ title: string; options: Record<string, unknown> }> = [];
  const windows: Array<{ url: string; focus: ReturnType<typeof vi.fn>; navigate: ReturnType<typeof vi.fn> }> = [];
  const opened: string[] = [];
  const self = {
    location: { origin: ORIGIN },
    addEventListener: (type: string, listener: Listener) => { listeners[type] = listener; },
    skipWaiting: () => undefined,
    registration: {
      showNotification: (title: string, options: Record<string, unknown>) => {
        shown.push({ title, options });
        return Promise.resolve();
      },
    },
    clients: {
      matchAll: () => Promise.resolve(windows),
      openWindow: (url: string) => { opened.push(url); return Promise.resolve(null); },
    },
  };
  const source = substituteWorker(workerSource, { build: "test", shell: ["/"], extras: [], push });
  new Function("self", source)(self);
  const fire = async (type: string, event: Record<string, unknown>) => {
    const pending: Promise<unknown>[] = [];
    listeners[type]!({ ...event, waitUntil: (p: Promise<unknown>) => pending.push(p) });
    await Promise.all(pending);
  };
  const push_ = (payload: unknown) =>
    fire("push", { data: payload === undefined ? null : { json: () => {
      if (payload instanceof Error) throw payload;
      return payload;
    } } });
  const click = (link: unknown) =>
    fire("notificationclick", { notification: { close: vi.fn(), data: { link } } });
  return { listeners, shown, windows, opened, push: push_, click };
}

const generic = (catalogue as unknown as { push: { generic: { title: string; body: string } } }).push.generic;

describe("the worker's push listener", () => {
  it("words a known code from the catalogue, its params filled, a missing one left visible", async () => {
    const worker = bootWorker();
    await worker.push({ data: {
      code: "tracker.ratio_low", params: JSON.stringify({ tracker: "c411", ratio: 1.12, threshold: 1.2 }),
      link: "/trackers/c411", tag: "ratio-c411",
    } });
    expect(worker.shown).toEqual([{ title: "Low ratio on C411", options: expect.objectContaining({
      body: "1.12 under 1.2 ({{missing}})", tag: "ratio-c411", data: { link: "/trackers/c411" },
    }) }]);
  });

  it("renotifies a tagged push, so a repeated alert replaces the previous one and still rings", async () => {
    const worker = bootWorker();
    await worker.push({ data: { code: "system.supervisor_down", params: "{}", link: "/system", tag: "system.supervisor_down" } });
    expect(worker.shown[0]!.options).toEqual(expect.objectContaining({ tag: "system.supervisor_down", renotify: true }));
  });

  // « Est arrivé » rang twice for one film: its process died while the push left, and the next one sent it again.
  it("replaces without ringing again a push the server may already have sent", async () => {
    const worker = bootWorker();
    await worker.push({ data: { code: "acquisition.arrived", params: "{}", link: "/", tag: "arrived:a", resent: "true" } });
    expect(worker.shown[0]!.options).toEqual(expect.objectContaining({ tag: "arrived:a", renotify: false }));
  });

  it("names the torrent client that did not answer a scheduled job", async () => {
    const worker = bootWorker(pushCatalogues({ fr: french, en: catalogue }));
    for (const language of ["fr", "en"]) {
      await worker.push({ data: {
        code: "system.run_failed.client_down", params: JSON.stringify({ job: "grab", service: "qbittorrent" }), language,
      } });
    }
    expect(worker.shown[0]!.options.body).toContain(french.screens.system.job.grab);
    expect(worker.shown.map((one) => one.options.body)).toEqual([
      expect.stringContaining("qBittorrent"), expect.stringContaining("qBittorrent"),
    ]);
  });

  // A CLOSED PHONE SHOWS FOUR LINES OF A BODY, and cuts the rest: what came of the dead download was the part cut.
  it.each(["fr", "en"])("says what came of a dead download before the phone cuts the text, in %s", async (language) => {
    const long = (name: string) => `${name}.2003.EXTENDED.MULTi.VFF.2160p.UHD.BluRay.REMUX.HDR.DV.HEVC-GROUP`;
    const params = JSON.stringify({ title: "An Invented Film: The Return", stopped: long("An.Invented.Film"), release: long("Invented.Film") });
    const worker = bootWorker(pushCatalogues({ fr: french, en: catalogue }));
    await worker.push({ data: { code: "acquisition.arrived.replaced", params, language } });
    await worker.push({ data: { code: "acquisition.arrived.stopped", params, language } });
    const [replaced, stopped] = worker.shown.map((one) => String(one.options.body));
    expect(replaced.slice(0, 140)).toContain("Invented.Film.2003");
    expect(replaced).not.toContain(long("An.Invented.Film"));
    expect(stopped.length).toBeLessThan(140);
  });

  it("says that a disk lacks room for what waits, never a threshold it is not under", async () => {
    const worker = bootWorker(pushCatalogues({ fr: french, en: catalogue }));
    for (const language of ["fr", "en"]) {
      await worker.push({ data: { code: "system.disk_full.followed", params: JSON.stringify({ disk: "Disk 2", item: "A Show S01E01, A Show S01E02" }), language } });
    }
    expect(worker.shown.map((one) => one.options.body)).toEqual([
      "Disk 2 n'a pas assez de place libre pour A Show S01E01, A Show S01E02.", // french-ok: the rendered sentence
      "Disk 2 does not have enough free space for A Show S01E01, A Show S01E02.",
    ]);
  });

  it("sets no `renotify` on an untagged push — the browser throws on `renotify` without a tag", async () => {
    const worker = bootWorker();
    await worker.push({ data: { code: "system.supervisor_down", params: "{}", link: "/system" } });
    expect(worker.shown[0]!.options).not.toHaveProperty("renotify");
    expect(worker.shown[0]!.options).not.toHaveProperty("tag");
  });

  it("words a push in the RECIPIENT's language, the message's `language` (FG-2 A)", async () => {
    const worker = bootWorker();
    const words = (french as unknown as { push: { tracker: { ratio_low: { title: string } } } }).push.tracker.ratio_low;
    await worker.push({ data: { code: "tracker.ratio_low", params: JSON.stringify({ tracker: "c411" }), language: "fr" } });
    await worker.push({ data: { code: "tracker.ratio_low", params: JSON.stringify({ tracker: "c411" }), language: "en" } });
    expect(worker.shown.map((one) => one.title)).toEqual([words.title.replace("{{tracker}}", "C411"), "Low ratio on C411"]);
  });

  // A scheduled job that failed pushed nothing (preprod reading of 2026-12-25); its push carries the job's id, and
  // the device names it from the catalogue.
  it("names a failed scheduled job in the recipient's words, and leaves an id it does not know as it came", async () => {
    const worker = bootWorker();
    const words = french.screens.system.job;
    await worker.push({ data: { code: "system.run_failed.job", params: JSON.stringify({ job: "search" }), language: "fr" } });
    await worker.push({ data: { code: "system.run_failed.job", params: JSON.stringify({ job: "new-job" }), language: "fr" } });
    expect(worker.shown[0]!.options.body).toContain(words.search);
    expect(worker.shown[0]!.options.body).not.toContain("« search »"); // french-ok: the rendered quotes
    expect(worker.shown[1]!.options.body).toContain("new-job");
  });

  // « c411 désactivé », « L'étape dispatch a échoué », « Superviseur » where Système says « Moteur » (rehearsal, 2026-12-30).
  it("names a tracker, a step and a service as the screens name them, in the recipient's language", async () => {
    const worker = bootWorker(pushCatalogues({ fr: french, en: catalogue }));
    const body = async (code: string, params: object, language = "fr") => {
      await worker.push({ data: { code, params: JSON.stringify(params), language } });
      const note = worker.shown.at(-1)!;
      return `${note.title} | ${note.options.body as string}`;
    };
    expect(await body("tracker.disabled", { tracker: "c411" })).toContain(`${french.settings.subjects.c411} désactivé |`); // french-ok: the rendered words
    expect(await body("system.run_failed", { step: "dispatch" })).toContain(french.screens.run.step.dispatch);
    expect(await body("system.run_failed", { step: "dispatch" }, "en")).toContain(catalogue.screens.run.step.dispatch);
    expect(await body("system.service_down", { service: "supervisor, tmdb, omdb" }))
      .toContain(`${french.screens.system.service.supervisor}, TMDB, OMDb `);
    expect(await body("system.service_down", { service: "Disk 2" })).toContain("Disk 2 ");
    expect(await body("system.supervisor_down", {})).toContain(french.screens.system.service.supervisor);
  });

  it("says which episodes came, and names the follows that ended", async () => {
    const worker = bootWorker(pushCatalogues({ fr: french, en: catalogue }));
    const said = async (code: string, params: object) => {
      await worker.push({ data: { code: `acquisition.arrived.${code}`, params: JSON.stringify(params), language: "fr" } });
      return (worker.shown.at(-1)!.options.body as string).replaceAll("\u00a0", " ");
    };
    const title = "The Forgotten Lighthouse";
    expect(await said("episode", { title, episode: "S02E03" })).toBe(`${title} — S02E03 est disponible.`); // french-ok: rendered
    expect(await said("episodes", { title, first: "S02E03", last: "E06" })).toBe(`${title} — S02E03 à E06 sont disponibles.`); // french-ok: rendered
    expect(await said("episode_count", { title, count: 9 })).toBe(`${title} — 9 épisodes sont disponibles.`); // french-ok: rendered
    expect(await said("better", { title })).toBe(`Une meilleure version de ${title} est arrivée.`); // french-ok: rendered
    expect(await said("better_quality", { title, quality: "2160p" })).toBe(`${title} est maintenant en 2160p.`); // french-ok: rendered
    expect(await said("follows_ended_more", { titles: "Alpha, Beta, Gamma", others: 6 })).toMatch(/: Alpha, Beta, Gamma et 6 autres\.$/); // french-ok: rendered
  });

  it.each([
    ["no language", undefined],
    ["a language the interface does not speak", "de"],
    ["a language that is no string", 7],
  ])("words a push in English for %s (OPEN-2 B)", async (_label, language) => {
    const worker = bootWorker();
    await worker.push({ data: { code: "tracker.ratio_low", params: JSON.stringify({ tracker: "c411" }), language } });
    expect(worker.shown[0]!.title).toBe("Low ratio on C411");
  });

  it.each([
    ["an unknown code", { data: { code: "nobody.knows", params: "{}", link: "/" } }],
    ["a code naming a namespace, not an entry", { data: { code: "tracker", link: "/" } }],
    ["no code at all", { data: {} }],
    ["unparseable params", { data: { code: "tracker.ratio_low", params: "{not json", link: "/" } }],
    ["a payload that is not JSON", new Error("not json")],
    ["no payload", undefined],
  ])("shows the generic line for %s — never silence", async (_label, payload) => {
    const worker = bootWorker();
    await worker.push(payload);
    expect(worker.shown).toHaveLength(1);
    if (_label === "unparseable params") {
      expect(worker.shown[0]!.title).toBe("Low ratio on {{tracker}}");
    } else {
      expect(worker.shown[0]!.title).toBe(generic.title);
      expect(worker.shown[0]!.options.body).toBe(generic.body);
    }
  });

  it.each(["fr", "en"] as const)("words a reason it does not know with its type's own line, in %s", async (language) => {
    const words = (language === "fr" ? french : catalogue) as unknown as {
      push: { crossseed: { failed: { title: string; body: string } } };
    };
    const line = words.push.crossseed.failed;
    const worker = bootWorker({ fr: pushTexts(french), en: pushTexts(catalogue) });
    await worker.push({ data: {
      code: "crossseed.failed.a_reason_added_later", language,
      params: JSON.stringify({ title: "Ted Lasso S04E08", tracker: "c411" }),
    } });
    expect(worker.shown[0]!.title).toBe(line.title);
    expect(worker.shown[0]!.options.body).toBe(line.body.replace("{{title}}", "Ted Lasso S04E08").replace("{{tracker}}", "C411"));
  });

  it.each([
    ["https://evil.example/x"], ["//evil.example/x"], ["/\\evil.example"], ["trackers"], [42], [null],
  ])("opens the root for a hostile or malformed link %s", async (link) => {
    const worker = bootWorker();
    await worker.push({ data: { code: "x", link } });
    expect(worker.shown[0]!.options.data).toEqual({ link: "/" });
  });
});

describe("the worker's notificationclick listener", () => {
  it("opens a window at the message's page when none is open", async () => {
    const worker = bootWorker();
    await worker.click("/trackers/c411?tab=torrents");
    expect(worker.opened).toEqual(["/trackers/c411?tab=torrents"]);
  });

  it("focuses an open window of the application and sends it to the page", async () => {
    const worker = bootWorker();
    const open = { url: `${ORIGIN}/acquisition`, focus: vi.fn(), navigate: vi.fn(() => Promise.resolve()) };
    open.focus.mockImplementation(() => Promise.resolve(open));
    worker.windows.push(open);
    await worker.click("/trackers");
    expect(open.focus).toHaveBeenCalled();
    expect(open.navigate).toHaveBeenCalledWith("/trackers");
    expect(worker.opened).toEqual([]);
  });

  it("opens a window at the page when the open one cannot be navigated (an uncontrolled client)", async () => {
    const worker = bootWorker();
    const open = {
      url: `${ORIGIN}/acquisition`,
      focus: vi.fn(),
      navigate: vi.fn(() => Promise.reject(new TypeError("not controlled"))),
    };
    open.focus.mockImplementation(() => Promise.resolve(open));
    worker.windows.push(open);
    await worker.click("/trackers");
    expect(open.navigate).toHaveBeenCalledWith("/trackers");
    expect(worker.opened).toEqual(["/trackers"]);
  });

  // A LOAD LOSES WHAT IS NOT SAVED: the page goes there by its router, and the worker loads it only where it does not.
  it.each([
    ["takes the tap", true, []],
    ["says no: the sign-in screen", false, ["/trackers"]],
    ["says nothing: an older page, or a frozen one", undefined, ["/trackers"]],
  ])("a window that %s", async (_label, answer, navigated) => {
    vi.useFakeTimers();
    const worker = bootWorker();
    const open = {
      url: `${ORIGIN}/settings/ranking`, focus: vi.fn(), navigate: vi.fn(() => Promise.resolve()),
      postMessage: vi.fn((_said: object, [port]: MessagePort[]) => {
        if (answer !== undefined) port!.postMessage(answer);
      }),
    };
    open.focus.mockImplementation(() => Promise.resolve(open));
    worker.windows.push(open);
    const done = worker.click("/trackers");
    if (answer === undefined) await vi.advanceTimersByTimeAsync(3_000);
    await done;
    vi.useRealTimers();
    expect(open.postMessage.mock.calls[0]![0]).toMatchObject({ type: "notification-tap", link: "/trackers" });
    expect(open.navigate.mock.calls.flat()).toEqual(navigated);
    expect(worker.opened).toEqual([]);
  });

  it("never follows a link off the application", async () => {
    const worker = bootWorker();
    await worker.click("https://evil.example/");
    expect(worker.opened).toEqual(["/"]);
  });
});

describe("the build's substitution", () => {
  it("writes the four placeholders, the push words included", () => {
    const built = substituteWorker(workerSource, {
      build: "b1", shell: ["/"], extras: [], push: pushCatalogues({ fr: french, en: catalogue }),
    });
    for (const placeholder of PLACEHOLDERS) expect(built).not.toContain(placeholder);
    expect(built).toContain(JSON.stringify(generic.title));
  });

  it("writes a push text holding replacement patterns ($&, $', $`) as it is", async () => {
    const text = "Ratio $& $' $` $$ $1";
    const worker = bootWorker({ ...CATALOGUES, en: { ...TEST_TEXTS, generic: { title: text, body: text } } });
    await worker.push({ data: { code: "nobody.knows" } });
    expect(worker.shown[0]).toEqual({ title: text, options: expect.objectContaining({ body: text }) });
  });

  it("refuses a worker whose __PUSH_TEXTS__ survived", () => {
    const doubled = workerSource.replace("__PUSH_TEXTS__", "__PUSH_TEXTS__ || __PUSH_TEXTS__");
    expect(() => substituteWorker(doubled, { build: "b", shell: ["/"], extras: [], push: CATALOGUES }))
      .toThrow(/placeholder survived/);
  });

  it("refuses a catalogue without the generic line", () => {
    expect(() => pushTexts({ push: { tracker: {} } })).toThrow(/push.generic/);
    expect(() => pushTexts({})).toThrow(/push.generic/);
  });

  it("refuses a language whose catalogue holds no generic line, naming it", () => {
    expect(() => pushCatalogues({ fr: french, en: {} })).toThrow(/en\.json/);
    expect(() => pushCatalogues({ fr: {}, en: catalogue })).toThrow(/fr\.json/);
  });
});
