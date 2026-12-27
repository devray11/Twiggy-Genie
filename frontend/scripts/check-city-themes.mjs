import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import ts from "typescript";

const source = await readFile(
  new URL("../src/theme/cityThemes.ts", import.meta.url),
  "utf8",
);
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2020 },
});
const moduleUrl = `data:text/javascript;base64,${Buffer.from(outputText).toString("base64")}`;
const { CITY_NAMES, CITY_THEMES, loadCityThemes } = await import(moduleUrl);

assert.deepEqual(Object.keys(CITY_THEMES), CITY_NAMES);
assert.equal(CITY_NAMES.length, 6);
assert.ok(CITY_NAMES.every((city) => CITY_THEMES[city].tagline));

const fallback = await loadCityThemes(async () => {
  throw new Error("theme endpoint unavailable");
});
assert.deepEqual(fallback, CITY_THEMES);

const remote = await loadCityThemes(async () => ({
  Bengaluru: {
    accent_palette: ["#123456", "#234567", "#345678"],
    hero_mood: "remote-mood",
    tagline: "Remote city story",
    ambient_gradient: ["#456789", "#56789A", "#6789AB"],
  },
}));
assert.equal(remote.Bengaluru.accent, "#123456");
assert.equal(remote.Bengaluru.tagline, "Remote city story");
assert.equal(remote.Mumbai.tagline, CITY_THEMES.Mumbai.tagline);

console.log("City themes: 6 cities covered; remote override and failure fallback passed.");
