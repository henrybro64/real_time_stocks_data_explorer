#!/usr/bin/env node
// Lists translation keys defined in src/app/i18n.tsx and
// src/views/research/twResearchI18n.ts that no source file references (#236).
//
// A key counts as used when its literal appears in non-test src, or when it
// starts with a dynamic prefix such as `research.tw.blocker.${x}` or
// "rankings.notice." + x. Keys only referenced from tests are listed apart.
//
// Usage (from frontend/): node scripts/find-unused-i18n-keys.mjs [--json]

import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";

const ROOT = new URL("..", import.meta.url).pathname;
const SRC = join(ROOT, "src");
const TESTS = join(ROOT, "tests");
const APP_I18N = join(SRC, "app/i18n.tsx");
const TW_I18N = join(SRC, "views/research/twResearchI18n.ts");

const SOURCE_FILE_RE = /\.(tsx?|jsx?|mjs)$/;
const TEST_FILE_RE = /\.(test|spec)\.[tj]sx?$/;
const APP_UNION_RE = /^\s*\| "(\w+(?:\.\w+)+)"\s*;?$/;
const APP_ENTRY_RE = /^\s*"(\w+(?:\.\w+)+)":/;
const TW_INLINE_RE = /^\s*\[\s*"(\w+(?:\.\w+)+)",/;
const TW_OPEN_RE = /^\s*\[\s*$/;
const TW_NEXT_RE = /^\s*"(\w+(?:\.\w+)+)",\s*$/;
const TEMPLATE_PREFIX_RE = /`(\w+(?:\.\w+)+\.)\$\{/g;
const CONCAT_PREFIX_RE = /["'](\w+(?:\.\w+)+\.)["']\s*\+/g;

function walk(dir) {
  const out = [];
  for (const name of readdirSync(dir)) {
    if (name === "node_modules" || name.startsWith(".")) continue;
    const path = join(dir, name);
    if (statSync(path).isDirectory()) {
      out.push(...walk(path));
    } else if (SOURCE_FILE_RE.test(name)) {
      out.push(path);
    }
  }
  return out;
}

const isTest = (path) => TEST_FILE_RE.test(path) || path.startsWith(TESTS);

function addKey(keys, key, file) {
  if (!keys.has(key)) keys.set(key, file);
}

function collectAppKeys(keys) {
  for (const line of readFileSync(APP_I18N, "utf8").split("\n")) {
    const match = APP_UNION_RE.exec(line) ?? APP_ENTRY_RE.exec(line);
    if (match) addKey(keys, match[1], "app/i18n.tsx");
  }
}

function collectTwKeys(keys) {
  const lines = readFileSync(TW_I18N, "utf8").split("\n");
  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index];
    const inline = TW_INLINE_RE.exec(line);
    if (inline) {
      addKey(keys, inline[1], "views/research/twResearchI18n.ts");
      continue;
    }
    if (TW_OPEN_RE.test(line)) {
      const next = TW_NEXT_RE.exec(lines[index + 1] ?? "");
      if (next) addKey(keys, next[1], "views/research/twResearchI18n.ts");
    }
  }
}

function definedKeys() {
  const keys = new Map();
  collectAppKeys(keys);
  collectTwKeys(keys);
  return keys;
}

// Strip key definitions so they don't count as references to themselves.
function referenceText(path) {
  const text = readFileSync(path, "utf8");
  if (path === TW_I18N) return "";
  if (path !== APP_I18N) return text;
  return text
    .split("\n")
    .filter((line) => !APP_UNION_RE.test(line) && !APP_ENTRY_RE.test(line))
    .join("\n");
}

function dynamicPrefixes(text) {
  const prefixes = new Set();
  for (const pattern of [TEMPLATE_PREFIX_RE, CONCAT_PREFIX_RE]) {
    for (const match of text.matchAll(pattern)) prefixes.add(match[1]);
  }
  return [...prefixes].sort((a, b) => a.localeCompare(b));
}

const keys = definedKeys();
const files = [...walk(SRC), ...walk(TESTS)];
const prodText = files.filter((f) => !isTest(f)).map(referenceText).join("\n");
const testText = files.filter(isTest).map(referenceText).join("\n");
const prefixes = dynamicPrefixes(prodText);

const quoted = (text, key) =>
  text.includes(`"${key}"`) || text.includes(`'${key}'`) || text.includes(`\`${key}\``);

const unused = [];
const testOnly = [];
for (const [key, file] of keys) {
  if (quoted(prodText, key) || prefixes.some((p) => key.startsWith(p))) continue;
  (quoted(testText, key) ? testOnly : unused).push({ key, file });
}

if (process.argv.includes("--json")) {
  console.log(JSON.stringify({ defined: keys.size, prefixes, unused, testOnly }, null, 2));
} else {
  console.log(`Defined keys: ${keys.size}`);
  console.log(`Dynamic prefixes treated as used: ${prefixes.join(", ")}`);
  console.log(`\nUnused (no reference in src or tests): ${unused.length}`);
  for (const { key, file } of unused) console.log(`  ${key}  (${file})`);
  console.log(`\nTest-only (referenced only from tests): ${testOnly.length}`);
  for (const { key, file } of testOnly) console.log(`  ${key}  (${file})`);
  console.log(`\nScanned ${files.length} files under ${relative(ROOT, SRC)}/ and ${relative(ROOT, TESTS)}/`);
}
