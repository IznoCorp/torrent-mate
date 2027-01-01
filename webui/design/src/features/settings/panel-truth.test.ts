// What a setting's panel and a secret's panel say and offer is true.
//
// WHAT MAKES THIS NON-VACUOUS. Each case is a sentence or a control read on the produced descriptor: a typed cron had
// no « Valider », an absent secret was told « on sait qu'elle est posée », and the note sent the person to a bar the
// panel covers. A secret's two notes are read from the catalogue by their keys, which are two different sentences.
import { beforeAll, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { producerFor, type PanelDescriptor } from "../../ui/panel/contract";
import { secretsQuery, settingsQuery } from "./queries";

vi.mock("../../lib/shell-doors", () => ({
  toast: { show: vi.fn() }, redraw: vi.fn(), panel: { close: vi.fn(), produce: vi.fn() }, dialog: undefined,
  icons: {}, bridge: {}, screens: {},
}));
vi.mock("../../lib/verbs", () => ({ registerVerb: vi.fn() }));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  heldRights: () => ({ forbidden: [], holds: () => true }),
}));
vi.mock("../../lib/store-access", () => ({ store: { touch: vi.fn() }, useStoreContent: () => 0 }));

const TOPICS = [{
  id: "passages", fileNames: ["schedules"], files: [{ name: "schedules", digest: "d" }],
  settings: [
    { file: "schedules", key: "schedules.jobs.search.cron", type: "schedule", raw: "40 3 * * *" },
    { file: "schedules", key: "schedules.enabled", type: "boolean", raw: true },
    { file: "watch_seed", key: "rwk.disk_ceiling_gb", type: "number", raw: 100 },
    { file: "disks", key: "disks", type: "structure", raw: [{ id: "disk-a", path: "/Volumes/Disk A" }] },
    { file: "ranking", key: "ranking.fallback_codecs", type: "list", raw: ["x265", "x264", "av1", "vp9"] },
  ],
}];
const SECRETS = [{ key: "TMDB_API_KEY", defined: true }, { key: "OMDB_API_KEY", defined: false }];

/** The cache a producer reads, holding the settings and the secrets. */
const cache = {
  held: <Data,>(key: readonly unknown[]): Data | undefined =>
    (key[0] === settingsQuery.queryKey[0] ? TOPICS : key[0] === secretsQuery.queryKey[0] ? SECRETS : undefined) as Data | undefined,
};

type Block = { type: string; text?: string; actions?: ({ target?: Record<string, string> } | null)[] };

/** One panel's blocks, nulls left out. */
function blocks(kind: string, subject: string): Block[] {
  const descriptor = producerFor(kind)!(subject, cache as never) as PanelDescriptor;
  return (descriptor.blocs as (Block | null)[]).filter((block): block is Block => block !== null);
}

/** The targets of a panel's actions. */
const targets = (kind: string, subject: string) => blocks(kind, subject)
  .flatMap((block) => block.actions ?? []).flatMap((action) => Object.keys(action?.target ?? {}));

/** The notes of a panel, joined. */
const notes = (kind: string, subject: string) => blocks(kind, subject)
  .filter((block) => block.type === "note").map((block) => block.text).join(" | ");

beforeAll(async () => {
  await i18next.changeLanguage("fr");
  await import("./panel-setting");
  await import("./panel-secret");
});

describe("a setting's panel", () => {
  it("offers « Valider » to a typed schedule", () => {
    expect(targets("setting", "schedules:schedules.jobs.search.cron")).toContain("commitsetting");
  });

  it("offers none to a switch nothing changed: it files on its tap", () => {
    expect(targets("setting", "schedules:schedules.enabled")).not.toContain("commitsetting");
  });

  it("names no file nor key over a bound of RWK, which its own page opens", () => {
    const head = (subject: string) => (producerFor("setting")!(subject, cache as never) as PanelDescriptor).meta;
    expect(head("watch_seed:rwk.disk_ceiling_gb")).toEqual([]);
    expect(head("schedules:schedules.enabled")).toHaveLength(1);
  });

  it("says where the save bar is: under the panel, which a value applied closes", () => {
    const said = notes("setting", "schedules:schedules.jobs.search.cron");
    expect(said).toContain("Une valeur validée referme ce panneau"); // french-ok: the note's own words
    expect(said).not.toContain("Fermez ce panneau"); // french-ok: the instruction the note gave
    expect(said).not.toContain("tant que la barre du bas n'est pas utilisée"); // french-ok: the sentence that named a covered bar
  });
});

describe("a secret's panel", () => {
  /** The note of a secret that is set, and the note of one that is not, as the catalogue words them. */
  const posed = () => i18next.t("panels.secret.neverReturned");
  const absent = () => i18next.t("panels.secret.absentNote");

  it("says the value is posed only when it is", () => {
    expect(notes("secret", "TMDB_API_KEY")).toContain(posed());
    expect(notes("secret", "TMDB_API_KEY")).not.toContain(absent());
  });

  it("says an absent secret is absent", () => {
    const said = notes("secret", "OMDB_API_KEY");
    expect(posed()).not.toBe(absent());
    expect(said).not.toContain(posed());
    expect(said).toContain(absent());
  });
});

// Preprod reading of 2026-12-26.
describe("what a panel says of what it cannot do, and of what it holds", () => {
  it("promises no save to a structure, which has no field to edit", () => {
    expect(notes("setting", "disks:disks")).not.toContain(i18next.t("panels.setting.nothingWritten"));
    expect(notes("setting", "schedules:schedules.jobs.search.cron")).toContain(i18next.t("panels.setting.nothingWritten"));
  });

  it("names every member of a list in « Valeur enregistrée », as the field above it does", () => {
    const facts = blocks("setting", "ranking:ranking.fallback_codecs")
      .find((block) => block.type === "faits") as unknown as { lignes: { v: string }[] };
    expect(facts.lignes[0].v).toBe("x265, x264, av1, vp9");
  });

  /** The words of a secret panel's first act. */
  const act = (key: string) => (blocks("secret", key).flatMap((block) => block.actions ?? [])[0] as { text?: string }).text;

  it("offers to define an absent secret, and to replace one that is set", () => {
    expect(act("OMDB_API_KEY")).toBe(i18next.t("panels.secret.define"));
    expect(act("TMDB_API_KEY")).toBe(i18next.t("panels.secret.replace"));
    expect(i18next.t("panels.secret.define")).not.toBe(i18next.t("panels.secret.replace"));
  });

  it("labels the field « value », never « key »: an address is a secret too", () => {
    expect(i18next.t("panels.secret.newKeyLabel").toLowerCase()).not.toContain("clé"); // french-ok: the word the field must not say
    expect(i18next.t("panels.secret.newKeyPlaceholder").toLowerCase()).not.toContain("clé"); // french-ok: the word the field must not say
  });
});
