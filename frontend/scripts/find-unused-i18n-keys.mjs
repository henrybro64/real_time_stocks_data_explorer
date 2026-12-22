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
const KEY = String.raw`[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+`;

function walk(dir) {
  let out = [];
  for (const name of readdirSync(dir)) {
    if (name === "node_modules" || name.startsWith(".")) continue;
    const path = join(dir, name);
    if (statSync(path).isDirectory()) out = out.concat(walk(path));
    else if (/\.(tsx?|jsx?|mjs)$/.test(name)) out.push(path);
  }
  return out;
}

const isTest = (path) => /\.(test|spec)\.[tj]sx?$/.test(path) || path.startsWith(TESTS);

function definedKeys() {
  const keys = new Map();
  const add = (key, file) => {
    if (!keys.has(key)) keys.set(key, file);
  };
  for (const line of readFileSync(APP_I18N, "utf8").split("\n")) {
    const union = line.match(new RegExp(String.raw`^\s*\| "(${KEY})"\s*;?$`));
    const entry = line.match(new RegExp(String.raw`^\s*"(${KEY})":`));
    const match = union ?? entry;
    if (match) add(match[1], "app/i18n.tsx");
  }
  const twLines = readFileSync(TW_I18N, "utf8").split("\n");
  twLines.forEach((line, index) => {
    const inline = line.match(new RegExp(String.raw`^\s*\[\s*"(${KEY})",`));
    if (inline) add(inline[1], "views/research/twResearchI18n.ts");
    else if (/^\s*\[\s*$/.test(line)) {
      const next = twLines[index + 1]?.match(new RegExp(String.raw`^\s*"(${KEY})",\s*$`));
      if (next) add(next[1], "views/research/twResearchI18n.ts");
    }
  });
  return keys;
}

// Strip key definitions so they don't count as references to themselves.
function referenceText(path) {
  const text = readFileSync(path, "utf8");
  if (path === TW_I18N) return "";
  if (path !== APP_I18N) return text;
  return text
    .split("\n")
    .filter(
      (line) =>
        !new RegExp(String.raw`^\s*\| "${KEY}"\s*;?$`).test(line) &&
        !new RegExp(String.raw`^\s*"${KEY}":`).test(line),
    )
    .join("\n");
}

function dynamicPrefixes(text) {
  const prefixes = new Set();
  const patterns = [
    new RegExp(String.raw`\`(${KEY}\.)\$\{`, "g"),
    new RegExp(String.raw`["'](${KEY}\.)["']\s*\+`, "g"),
  ];
  for (const pattern of patterns) {
    for (const match of text.matchAll(pattern)) prefixes.add(match[1]);
  }
  return prefixes;
}

const keys = definedKeys();
const files = walk(SRC).concat(walk(TESTS));
const prodText = files.filter((f) => !isTest(f)).map(referenceText).join("\n");
const testText = files.filter(isTest).map(referenceText).join("\n");
const prefixes = dynamicPrefixes(prodText);

const quoted = (text, key) =>
  text.includes(`"${key}"`) || text.includes(`'${key}'`) || text.includes(`\`${key}\``);

const unused = [];
const testOnly = [];
for (const [key, file] of keys) {
  if (quoted(prodText, key) || [...prefixes].some((p) => key.startsWith(p))) continue;
  (quoted(testText, key) ? testOnly : unused).push({ key, file });
}

if (process.argv.includes("--json")) {
  console.log(JSON.stringify({ defined: keys.size, prefixes: [...prefixes], unused, testOnly }, null, 2));
} else {
  console.log(`Defined keys: ${keys.size}`);
  console.log(`Dynamic prefixes treated as used: ${[...prefixes].sort().join(", ")}`);
  console.log(`\nUnused (no reference in src or tests): ${unused.length}`);
  for (const { key, file } of unused) console.log(`  ${key}  (${file})`);
  console.log(`\nTest-only (referenced only from tests): ${testOnly.length}`);
  for (const { key, file } of testOnly) console.log(`  ${key}  (${file})`);
  console.log(`\nScanned ${files.length} files under ${relative(ROOT, SRC)}/ and ${relative(ROOT, TESTS)}/`);
}
