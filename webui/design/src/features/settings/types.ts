// Configuration — every editable setting
//
// The shapes this feature's reads answer, declared where the subject lives.

import type { Schemas } from "../../lib/contract-schemas";
import type { WriteRefusal } from "../../lib/pending-edits-door";

// One secret: what it is called, its key, and whether it is SET. Never its
// value — a value shown once is a value read by everything looking at the
// screen.
export type Secret = Schemas["Secret"];

// One editable setting, as `allSettings()` flattens one — the legacy
// settings-panel row (see refonte.html@60530dbd8's `SETTINGS`) merged with the
// enclosing rubric it belongs to (`topic`, once flattened). `raw` stays untyped: a setting's
// raw and current value can be a string, a number, or a nested structure
// (e.g. the `disks` array), and the source never declares which.
export type Setting = Schemas["Setting"] & { topic?: Record<string, unknown> };

// The settings screen's own mutable state, owned by the fragment and written by
// the document-level delegation: which rubric is open, the search text, the
// PENDING edits (a Map keyed by `settingId`), and the banners it still carries.
// A component READS it — it never replaces it — and re-reads on every store bump.
//
// `redemarrage` LEFT THIS OBJECT at B-343. A restart owed is a fact of the
// LAYER, answered by `/api/v1/config/status`, and the banner is a reader of that
// query: raised here it was raised on something nothing re-renders, so the
// operator saved, was told « Enregistré », and saw no banner at all.
export type SettingsState = {
  modifs: Map<string, unknown>;
  topic: string | null;
  q: string;
  conflict: boolean;
  /** The files the last save found moved under the editor. */
  conflictFiles: string[];
  /** Per file with pending edits, the digest it was read at when the first was filed;
   * renewed only by a write this interface made over that same version. The ranking
   * screen pins its typed weights here too, under the file's whole name. */
  digests: Map<string, string>;
  /** Per pending edit, the value its file held when the edit was made: what tells a setting another writer changed
   * since. The ranking screen keeps its typed weights' here too, under `<file>#<field>`. */
  bases: Map<string, unknown>;
  /** Per file, the write that carries its edits and is not answered: in flight, or held offline. */
  sent: Map<string, SentWrite>;
  /** The save under way, if any: there is one at a time. */
  saving: Promise<void> | null;
  /** Whether a restart was asked and the service has not answered on its new process yet. */
  restarting: boolean;
  /** Per secret whose write is out, which act asked it: one write of a secret at a time. */
  writingSecrets: Map<string, "replace" | "remove">;
  /** The list setting whose panel holds an empty row being typed, if any: the row is no pending edit. */
  adding: string | null;
  /** How many rows were taken into a list so far: what tells the next empty row from the one just taken. */
  rowsTaken: number;
  /** What a switch or a list was changed to in the panel on screen, and not validated: no pending edit, dropped
   * when the panel is left. A typed text needs none, the field holds it. */
  draft: SettingDraft | null;
  /** Per setting, the failure its last write earned — its status and the layer's
   * words — kept until it is written again. */
  refused: Map<string, WriteRefusal>;
};

/** A change made in a setting's panel: the setting, its value, and the version of its file it was made over. */
export type SettingDraft = { identifier: string; value: unknown; digest: string; base: unknown };

/** One file's write as it left: the version it was made over, and each setting's value. */
export type SentWrite = { digest: string; values: Map<string, unknown> };

// One settings RUBRIC — the heading one navigates BY WHAT ONE WANTS TO CHANGE,
// never by file, and the settings it holds.
export type SettingsTopic = Schemas["SettingsTopic"];
