// 统计 frontend-v3/dist 的构建产物体积（raw + gzip）。
// 用法: node scripts/measure-build.mjs [--json] [--out <file>] [--label <name>]
// 只读取 dist/，不会修改任何文件（--out 除外）。
import fs from "node:fs";
import path from "node:path";
import zlib from "node:zlib";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(__dirname, "..");
const distDir = path.join(root, "dist");
const staticDir = path.join(distDir, "static");

const argv = process.argv.slice(2);
const asJson = argv.includes("--json");
const outIdx = argv.indexOf("--out");
const outFile = outIdx >= 0 ? argv[outIdx + 1] : null;
const labelIdx = argv.indexOf("--label");
const label = labelIdx >= 0 ? argv[labelIdx + 1] : null;

function walk(dir) {
  if (!fs.existsSync(dir)) return [];
  const out = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) out.push(...walk(full));
    else if (entry.isFile()) out.push(full);
  }
  return out;
}

function gzipSize(buf, level) {
  return zlib.gzipSync(buf, { level }).length;
}

function fmt(n) {
  if (n >= 1024 * 1024) return (n / 1024 / 1024).toFixed(2) + " MB";
  if (n >= 1024) return (n / 1024).toFixed(1) + " KB";
  return n + " B";
}

const files = walk(distDir).sort();
const rows = files.map((full) => {
  const rel = path.relative(distDir, full).replace(/\\/g, "/");
  const buf = fs.readFileSync(full);
  const ext = path.extname(full).slice(1).toLowerCase();
  return {
    file: rel,
    ext,
    group: path.extname(full).slice(1).toLowerCase() || "(none)",
    raw: buf.length,
    gzip: gzipSize(buf, 9),
  };
});

const byGroup = new Map();
for (const row of rows) {
  const g = byGroup.get(row.group) ?? { group: row.group, count: 0, raw: 0, gzip: 0 };
  g.count += 1;
  g.raw += row.raw;
  g.gzip += row.gzip;
  byGroup.set(row.group, g);
}

const assetRows = rows.filter((r) => r.file.startsWith("static/"));
const jsRows = assetRows.filter((r) => r.ext === "js");
const cssRows = assetRows.filter((r) => r.ext === "css");

const report = {
  generatedAt: new Date().toISOString(),
  label,
  dist: distDir,
  totals: {
    all: { count: rows.length, raw: rows.reduce((a, r) => a + r.raw, 0), gzip: rows.reduce((a, r) => a + r.gzip, 0) },
    js: { count: jsRows.length, raw: jsRows.reduce((a, r) => a + r.raw, 0), gzip: jsRows.reduce((a, r) => a + r.gzip, 0) },
    css: { count: cssRows.length, raw: cssRows.reduce((a, r) => a + r.raw, 0), gzip: cssRows.reduce((a, r) => a + r.gzip, 0) },
  },
  rows,
};

if (asJson) {
  const text = JSON.stringify(report, null, 2);
  if (outFile) fs.writeFileSync(outFile, text + "\n");
  else console.log(text);
} else {
  const lines = [];
  if (label) lines.push(`# ${label}`);
  lines.push(`${"file".padEnd(64)} ${"raw".padStart(12)} ${"gzip".padStart(12)}`);
  for (const r of assetRows.sort((a, b) => b.raw - a.raw)) {
    lines.push(`${r.file.padEnd(64)} ${fmt(r.raw).padStart(12)} ${fmt(r.gzip).padStart(12)}`);
  }
  lines.push("");
  lines.push(
    `JS  ${jsRows.length} files  raw=${fmt(report.totals.js.raw)}  gzip=${fmt(report.totals.js.gzip)}   ` +
      `CSS ${cssRows.length} files  raw=${fmt(report.totals.css.raw)}  gzip=${fmt(report.totals.css.gzip)}`,
  );
  lines.push(
    `dist/static 合计: raw=${fmt(assetRows.reduce((a, r) => a + r.raw, 0))}  gzip=${fmt(assetRows.reduce((a, r) => a + r.gzip, 0))}`,
  );
  const text = lines.join("\n");
  if (outFile) fs.writeFileSync(outFile, text + "\n");
  console.log(text);
  if (outFile) console.log(`\n已写入 ${outFile}`);
}
