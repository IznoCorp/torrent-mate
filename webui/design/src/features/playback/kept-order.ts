// A list read again keeps what it showed where it stood: a newcomer goes to the end, never above a row a finger is on.
import { useRef } from "react";

/**
 * The items, in the order first met.
 *
 * @param items The items, in the server's order.
 * @param keyOf What names one.
 * @returns The same items, those already shown first and in their places.
 */
export function useKeptOrder<Item>(items: readonly Item[], keyOf: (item: Item) => string): Item[] {
  const seen = useRef<string[]>([]);
  const ordered = keptOrder(seen.current, items, keyOf);
  seen.current = ordered.map(keyOf);
  return ordered;
}

/**
 * The same, as a function of what was shown before.
 *
 * @param before The keys shown, in order.
 * @param items The items, in the server's order.
 * @param keyOf What names one.
 * @returns The items ordered.
 */
export function keptOrder<Item>(before: readonly string[], items: readonly Item[], keyOf: (item: Item) => string): Item[] {
  const place = new Map(before.map((key, index) => [key, index]));
  return [...items].sort((a, b) => (place.get(keyOf(a)) ?? before.length) - (place.get(keyOf(b)) ?? before.length));
}
