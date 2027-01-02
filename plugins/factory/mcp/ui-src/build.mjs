import { build } from "esbuild";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const outDir = resolve(here, "../ui");
mkdirSync(outDir, { recursive: true });

const jsResult = await build({
  entryPoints: [resolve(here, "src/main.ts")],
  bundle: true,
  format: "iife",
  platform: "browser",
  target: ["es2022"],
  minify: true,
  write: false,
});

const js = jsResult.outputFiles[0].text;
const css = readFileSync(resolve(here, "src/styles.css"), "utf8");

const html = `<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Software Factory</title>
  <style>${css}</style>
</head>
<body>
  <div id="app"></div>
  <script>${js.replace(/<\/script/gi, "<\\/script")}</script>
</body>
</html>
`;

const outPath = resolve(outDir, "app.html");
writeFileSync(outPath, html, "utf8");
console.log(`Built ${outPath} (${Buffer.byteLength(html, "utf8")} bytes)`);
