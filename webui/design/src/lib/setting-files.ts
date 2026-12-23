// Which configuration files a save from the interface writes, and how one is named.
//
// IT LIVES IN `lib/` because more than one feature reads it (invariant 7: they
// never import each other): Réglages offers no field for a setting no save
// writes, and a page that offers a setting's control beside what it governs —
// a tracker's switch, the bound on parallel tunnels — offers none either. A
// control that files an edit nothing can write is a control that does nothing.

/** The files no save writes: the master's own keys, and what `local.json5` overrides. */
const NOT_SAVED: ReadonlySet<string> = new Set(["config", "local"]);

/**
 * Whether a setting of this file can be saved from here.
 *
 * @param file The file, as the catalogue names it.
 * @returns False for the master and the local override.
 */
export function savedFile(file: string): boolean {
  return !NOT_SAVED.has(file);
}

/**
 * The file a setting really lives in, as the save bar names it.
 *
 * A setting lives in a JSON5 file named by its concern, which the catalogue
 * names without its extension; a name that carries one keeps it.
 *
 * @param file The setting's file, as the catalogue names it.
 * @returns The file's name, with its extension.
 */
export function fileName(file: string): string {
  return file.includes(".") ? file : file + ".json5";
}
