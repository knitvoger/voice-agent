import { copyFile, mkdir, open, readFile, readdir, lstat, writeFile } from "node:fs/promises";
import { dirname, extname, join, relative, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";
import { validateCatalog } from "../site/catalog.mjs";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const siteFiles = ["index.html", "styles.css", "app.mjs", "catalog.mjs", "demos.json"];
const calculatorFiles = ["index.html", "styles.css", "app.mjs", "calculator.mjs", "prices.json", "favicon.svg"];
const media = new Set([".mp3", ".wav", ".ogg", ".m4a", ".flac", ".aac", ".opus", ".mp4", ".webm"]);
const assets = new Set([".html", ".css", ".js", ".mjs", ".json", ".svg", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".ico", ".woff", ".woff2", ...media]);
const marker = '<span id="build-info">Local preview (not deployed)</span>';

async function copyAsset(source, target) {
  const stat = await lstat(source);
  if (!stat.isFile()) throw new Error(`Only regular static files can be published: ${source}`);
  if (!assets.has(extname(source))) throw new Error(`Unsupported public asset: ${source}`);
  const handle = await open(source, "r");
  try {
    const header = Buffer.alloc(128);
    const { bytesRead } = await handle.read(header, 0, header.length, 0);
    if (header.subarray(0, bytesRead).toString().startsWith("version https://git-lfs.github.com/spec/v1")) {
      throw new Error(`Unresolved Git LFS pointer: ${source}. Run git lfs pull before building.`);
    }
  } finally {
    await handle.close();
  }
  await mkdir(dirname(target), { recursive: true });
  await copyFile(source, target);
}

async function copyDemo(source, target) {
  if (!(await lstat(source)).isDirectory()) throw new Error(`Demo must be a real directory: ${source}`);
  for (const entry of await readdir(source, { withFileTypes: true })) {
    if (entry.name === "README.md" && entry.isFile()) continue;
    if (entry.name.startsWith(".") || entry.isSymbolicLink()) throw new Error(`Private or linked asset in demo: ${join(source, entry.name)}`);
    if (entry.isDirectory()) await copyDemo(join(source, entry.name), join(target, entry.name));
    else await copyAsset(join(source, entry.name), join(target, entry.name));
  }
}

async function stampRevision(file, build) {
  const html = await readFile(file, "utf8");
  if (!html.includes(marker)) throw new Error(`Missing deployment commit marker: ${file}`);
  if (!build.sha) return;
  if (!/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(build.sha) || !/^[\w.-]+\/[\w.-]+$/.test(build.repository)) {
    throw new Error("Invalid deployment revision or repository.");
  }
  const link = `<a id="build-info" href="https://github.com/${build.repository}/commit/${build.sha}" title="${build.sha}" target="_blank" rel="noopener noreferrer">Commit ${build.sha.slice(0, 7)}</a>`;
  await writeFile(file, html.replace(marker, link));
}

export async function buildPages(sourceRoot, outputDir, build = {}) {
  if (!outputDir) throw new Error("Provide an empty output directory.");
  const source = resolve(sourceRoot, "site");
  const destination = resolve(outputDir);
  if (destination === source || destination.startsWith(source + sep) || source.startsWith(destination + sep)) {
    throw new Error("The output directory must not overlap the site source.");
  }
  const catalog = validateCatalog(JSON.parse(await readFile(join(source, "demos.json"), "utf8")));
  await mkdir(destination, { recursive: true });
  if ((await readdir(destination)).length) throw new Error(`Output directory is not empty: ${destination}`);
  for (const file of siteFiles) await copyAsset(join(source, file), join(destination, file));
  const calculator = resolve(sourceRoot, "tools", "cost_calculator");
  for (const file of calculatorFiles) await copyAsset(join(calculator, file), join(destination, "cost-lab", file));
  await copyAsset(join(calculator, "favicon.svg"), join(destination, "favicon.svg"));
  const routes = new Set(catalog.filter(demo => demo.status === "ready").map(demo => demo.href.slice(2)));
  for (const route of routes) {
    if (route !== "cost-lab/") await copyDemo(join(source, route), join(destination, route));
    if (!(await lstat(join(destination, route, "index.html"))).isFile()) throw new Error(`Demo has no index.html: ${route}`);
  }
  for (const page of ["index.html", "cost-lab/index.html"]) await stampRevision(join(destination, page), build);
  console.log(`Built ${routes.size} published demo routes at ${relative(process.cwd(), destination) || destination}`);
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  await buildPages(root, process.argv[2], { sha: process.env.GITHUB_SHA, repository: process.env.GITHUB_REPOSITORY });
}
