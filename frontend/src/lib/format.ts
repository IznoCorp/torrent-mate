/**
 * Shared French-locale display formatters (ACC-10 — one owner).
 *
 * Every date / size / duration / relative-time helper the UI shows lives here
 * once. Component-local copies previously drifted (e.g. a typographic vs
 * straight apostrophe in ``à l'instant``); this module is the single source of
 * truth. The run-outcome badge lookup delegates its vocabulary to
 * ``@/lib/outcome-labels`` (systeme-hub unified state labels).
 *
 * French-locale unit conventions: ``Go`` (gigaoctet) and ``To`` (téraoctet).
 */

import type { BadgeProps } from "@/components/ui/badge";
import {
  DEFAULT_OUTCOME,
  OUTCOME_LABEL,
  OUTCOME_TONE,
} from "@/lib/outcome-labels";

// ---------------------------------------------------------------------------
// Sizes
// ---------------------------------------------------------------------------

/**
 * Format a size in gigaoctets adaptively — ``Go`` below 1024, ``To`` above.
 *
 * One decimal maximum, with a trailing ``.0`` stripped so round values render
 * bare (``"12 Go"``, not ``"12.0 Go"``). Large libraries no longer display as
 * ``"20658.0 Go"`` but as ``"20.2 To"`` (U1, operator-reported).
 *
 * Args:
 *   gb: The value in gigaoctets.
 *
 * Returns:
 *   A formatted string like ``"238.5 Go"``, ``"12 Go"``, or ``"20.2 To"``.
 */
export function formatGb(gb: number): string {
  const inTb = gb >= 1024;
  const value = inTb ? gb / 1024 : gb;
  const rendered = value.toFixed(1).replace(/\.0$/, "");
  return `${rendered} ${inTb ? "To" : "Go"}`;
}

/**
 * Format a byte size as a compact human string (e.g. ``1.6 Go``).
 *
 * Args:
 *   bytes: The size in bytes.
 *
 * Returns:
 *   ``"—"`` for non-positive sizes, ``"X.Y Go"`` at or above 1 Go, else
 *   ``"N Mo"`` (never below 1 Mo).
 */
export function formatSize(bytes: number): string {
  if (bytes <= 0) return "—";
  const gb = bytes / 1_000_000_000;
  if (gb >= 1) return `${gb.toFixed(1)} Go`;
  const mb = bytes / 1_000_000;
  return `${String(Math.max(1, Math.round(mb)))} Mo`;
}

// ---------------------------------------------------------------------------
// Dates / durations / relative time
// ---------------------------------------------------------------------------

/**
 * Format an ISO 8601 UTC timestamp into a French-localised date+time string.
 *
 * Args:
 *   iso: The ISO 8601 UTC timestamp.
 *
 * Returns:
 *   A short date+time string formatted for the ``fr`` locale.
 */
export function formatDate(iso: string): string {
  return new Intl.DateTimeFormat("fr", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(new Date(iso));
}

/**
 * Format an ISO ``YYYY-MM-DD`` air date into a readable French long date.
 *
 * Used by the episode date popover — « 3 août 2026 », never the raw ISO token
 * (NE-DOIT-PAS-4). The date is parsed at NOON local time so a midnight-UTC value
 * cannot roll back a day in a negative-offset timezone.
 *
 * Args:
 *   isoDate: An ISO calendar date (``"2026-08-03"``), or ``null`` / empty.
 *
 * Returns:
 *   The long French date (« 3 août 2026 »), or ``null`` when the input is
 *   absent or unparseable — the caller then renders nothing rather than a bad
 *   date.
 */
export function formatAirDate(
  isoDate: string | null | undefined,
): string | null {
  if (isoDate == null || isoDate === "") {
    return null;
  }
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(isoDate);
  if (match === null) {
    return null;
  }
  const [, y, m, d] = match;
  const date = new Date(Number(y), Number(m) - 1, Number(d), 12, 0, 0);
  if (Number.isNaN(date.getTime())) {
    return null;
  }
  return new Intl.DateTimeFormat("fr", {
    day: "numeric",
    month: "long",
    year: "numeric",
  }).format(date);
}

/**
 * Format an ISO ``YYYY-MM-DD`` air date into a short French date.
 *
 * The compact sibling of {@link formatAirDate}, for a card chip where the long
 * form would not fit a phone row: « 25 déc. ». Same noon-local parsing.
 *
 * Args:
 *   isoDate: An ISO calendar date (``"2026-12-25"``), or ``null`` / empty.
 *
 * Returns:
 *   The short French date, or ``null`` when the input is absent or unparseable.
 */
export function formatAirDateShort(
  isoDate: string | null | undefined,
): string | null {
  if (isoDate == null || isoDate === "") {
    return null;
  }
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(isoDate);
  if (match === null) {
    return null;
  }
  const [, y, m, d] = match;
  const date = new Date(Number(y), Number(m) - 1, Number(d), 12, 0, 0);
  if (Number.isNaN(date.getTime())) {
    return null;
  }
  return new Intl.DateTimeFormat("fr", {
    day: "numeric",
    month: "short",
  }).format(date);
}

/**
 * Format a Unix-epoch float as a human-readable datetime in French.
 *
 * Args:
 *   epoch: Unix-epoch seconds, or ``null`` / ``undefined``.
 *
 * Returns:
 *   A ``fr-FR`` date+time string, or ``"—"`` when the epoch is nullish.
 */
export function formatDatetime(epoch: number | null | undefined): string {
  if (epoch == null) return "—";
  const d = new Date(epoch * 1000);
  return d.toLocaleString("fr-FR", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/**
 * Format a duration in seconds to a compact ``Xm Ys`` or ``Ys`` string.
 *
 * Args:
 *   seconds: Duration in seconds, or null/undefined.
 *
 * Returns:
 *   A human-readable duration string, or ``"—"`` if null.
 */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null) return "—";
  const s = Math.round(seconds);
  if (s < 60) return `${String(s)}s`;
  const mins = Math.floor(s / 60);
  const secs = s % 60;
  return `${String(mins)}m ${String(secs).padStart(2, "0")}s`;
}

/**
 * Format a Unix-epoch float as a relative-time string in French.
 *
 * Args:
 *   epoch: Unix-epoch seconds, or ``null`` / ``undefined``.
 *
 * Returns:
 *   A string like ``"il y a 12 min"``, ``"il y a 3 h"``, or ``"—"``.
 */
export function relativeTime(epoch: number | null | undefined): string {
  if (epoch == null) return "—";
  const diff = Date.now() - epoch * 1000;
  if (diff < 60_000) return "à l'instant";
  const mins = Math.floor(diff / 60_000);
  if (mins < 60) return `il y a ${String(mins)} min`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `il y a ${String(hours)} h`;
  const days = Math.floor(hours / 24);
  return `il y a ${String(days)} j`;
}

/**
 * Format a FUTURE epoch as a French relative delay — « dans 2 h ».
 *
 * The mirror of {@link relativeTime}, which is past-only: feeding it a future
 * instant silently yields « à l'instant », a false statement. A scheduled
 * instant already reached (the scheduler simply has not fired yet) reads
 * « imminente » rather than a negative delay.
 *
 * Args:
 *   epoch: Unix seconds, or null/undefined.
 *
 * Returns:
 *   The relative delay, or "—" when unknown.
 */
export function relativeTimeUntil(epoch: number | null | undefined): string {
  if (epoch == null) return "—";
  const diff = epoch * 1000 - Date.now();
  if (diff < 60_000) return "imminente";
  const mins = Math.floor(diff / 60_000);
  if (mins < 60) return `dans ${String(mins)} min`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `dans ${String(hours)} h`;
  const days = Math.floor(hours / 24);
  return `dans ${String(days)} j`;
}

// ---------------------------------------------------------------------------
// Pipeline run outcome → Badge tone + French label
// ---------------------------------------------------------------------------

/**
 * Look up the tone + label for a given pipeline run outcome string.
 *
 * Delegates to {@link OUTCOME_TONE} / {@link OUTCOME_LABEL} so the unified
 * state vocabulary (systeme-hub) has a single owner; unknown outcomes render
 * the raw outcome string on a neutral badge rather than a placeholder.
 *
 * Args:
 *   outcome: The pipeline outcome, or null.
 *
 * Returns:
 *   A ``{tone, label}`` pair for the Badge.
 */
export function runOutcomeInfo(outcome: string | null | undefined): {
  readonly tone: BadgeProps["tone"];
  readonly label: string;
} {
  if (outcome == null) return DEFAULT_OUTCOME;
  const tone = OUTCOME_TONE[outcome] ?? "neutral";
  const label = OUTCOME_LABEL[outcome] ?? outcome;
  return { tone, label };
}
