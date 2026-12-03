import { describe, expect, it } from "vitest";

import {
  catalogDisplayName,
  formatThemeSelectLabel,
  themeLabelMap,
} from "./membershipDisplay";

describe("membershipDisplay helpers (#384)", () => {
  it("prefers localized catalog names without inventing blanks", () => {
    const stock = {
      id: "TW:3711",
      name: "日月光投控",
      nameZhTw: "日月光投控",
      nameEn: "ASEH",
    };
    expect(catalogDisplayName(stock, "zh-TW")).toBe("日月光投控");
    expect(catalogDisplayName(stock, "en")).toBe("ASEH");
    expect(catalogDisplayName({ id: "TW:9999" }, "zh-TW")).toBe("");
    expect(catalogDisplayName(null, "en")).toBe("");
  });

  it("maps theme definition labels and formats disabled/unknown options", () => {
    const labels = themeLabelMap([
      { key: "tw-packaging-testing", label: "封測" },
      { key: "tw-thermal", label: "散熱" },
    ]);
    expect(labels.get("tw-packaging-testing")).toBe("封測");
    expect(
      formatThemeSelectLabel("tw-packaging-testing", labels, {
        disabled: false,
        disabledSuffix: " (disabled)",
        unknownLabel: "Unknown industry (tw-packaging-testing)",
      }),
    ).toBe("封測");
    expect(
      formatThemeSelectLabel("tw-packaging-testing", labels, {
        disabled: true,
        disabledSuffix: "（已停用）",
        unknownLabel: "未知產業（tw-packaging-testing）",
      }),
    ).toBe("封測（已停用）");
    expect(
      formatThemeSelectLabel("custom-widgets", labels, {
        disabled: false,
        disabledSuffix: " (disabled)",
        unknownLabel: "Unknown industry (custom-widgets)",
      }),
    ).toBe("Unknown industry (custom-widgets)");
  });
});
