/** Membership editor display helpers (#384) — catalog names + theme labels. */

export type CatalogStockName = {
  id: string;
  name?: string | null;
  nameEn?: string | null;
  nameZhTw?: string | null;
};

export type ThemeLabelSource = {
  key: string;
  label: string;
};

/** Prefer locale-appropriate catalog name; never invent missing names. */
export function catalogDisplayName(
  stock: CatalogStockName | null | undefined,
  language: "en" | "zh-TW",
): string {
  if (!stock) return "";
  const zh = (stock.nameZhTw ?? "").trim();
  const en = (stock.nameEn ?? "").trim();
  const fallback = (stock.name ?? "").trim();
  if (language === "en") {
    return en || fallback || zh;
  }
  return zh || fallback || en;
}

export function themeLabelMap(
  themes: ThemeLabelSource[] | null | undefined,
): Map<string, string> {
  const map = new Map<string, string>();
  for (const theme of themes ?? []) {
    const key = String(theme.key ?? "").trim();
    const label = String(theme.label ?? "").trim();
    if (!key) continue;
    map.set(key, label || key);
  }
  return map;
}

/** Select option text: theme definition label + localized disabled suffix. */
export function formatThemeSelectLabel(
  themeKey: string,
  labelsByKey: Map<string, string>,
  options: {
    disabled: boolean;
    disabledSuffix: string;
    unknownLabel: string;
  },
): string {
  const defined = labelsByKey.get(themeKey);
  const base = defined && defined.trim() ? defined.trim() : options.unknownLabel;
  return options.disabled ? `${base}${options.disabledSuffix}` : base;
}
