/**
 * Single TW stock-id boundary for the research page (#408).
 *
 * Mirrors backend `dedupe_stock_ids` (first_pass.py): trim, uppercase, and turn
 * a bare numeric code into `TW:<digits>`. Every id that enters the page model
 * (typed analyst input, candidate sets, frozen first-pass lists, scan lists)
 * goes through here before it is compared, so `2303` and `TW:2303` are the
 * same stock.
 */
export function normalizeTwStockId(raw: unknown): string {
  const key = String(raw ?? "").trim().toUpperCase();
  if (!key) return "";
  if (!key.startsWith("TW:") && /^\d+$/.test(key)) return `TW:${key}`;
  return key;
}

/** Order-preserving, de-duplicated, normalized ids; empty values dropped. */
export function normalizeTwStockIds(values: Iterable<unknown> | null | undefined): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const raw of values ?? []) {
    const id = normalizeTwStockId(raw);
    if (!id || seen.has(id)) continue;
    seen.add(id);
    out.push(id);
  }
  return out;
}
