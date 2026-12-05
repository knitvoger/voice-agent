import assert from "node:assert/strict";
import { test } from "node:test";
import { mkdir, mkdtemp, readFile, readdir, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { buildPages } from "./build-pages.mjs";
import { validateCatalog } from "../site/catalog.mjs";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const marker = '<span id="build-info">Local preview (not deployed)</span>';

async function fixture(t) {
  const dir = await mkdtemp(join(tmpdir(), "voice-agent-pages-test-"));
  t.after(() => rm(dir, { recursive: true, force: true }));
  const source = join(dir, "source");
  const demo = join(source, "site", "demos", "new-demo");
  await mkdir(demo, { recursive: true });
  for (const name of ["index.html", "styles.css", "app.mjs", "catalog.mjs"]) {
    await writeFile(join(source, "site", name), name === "index.html" ? marker : "");
  }
  const calculator = join(source, "tools", "cost_calculator");
  await mkdir(calculator, { recursive: true });
  for (const name of ["index.html", "styles.css", "app.mjs", "calculator.mjs", "prices.json", "favicon.svg"]) {
    await writeFile(join(calculator, name), name === "index.html" ? marker : "");
  }
  await writeFile(join(calculator, ".env"), "must not ship");
  await writeFile(join(calculator, "server.mjs"), "must not ship");
  await writeFile(join(demo, "index.html"), '<audio src="./sample.mp3"></audio>');
  await writeFile(join(demo, "sample.mp3"), Buffer.from([0xff, 0xfb, 0x90, 0x00]));
  await writeFile(join(demo, "README.md"), "not published");
  const catalog = [
    { id: "new-demo", title: "New demo", category: "Listen", description: "A demo", note: "Recorded", status: "ready", href: "./demos/new-demo/", action: "Listen" },
    { id: "later", title: "Later", category: "Discover", description: "Future demo", note: "Not added", status: "coming-soon" },
  ];
  await writeFile(join(source, "site", "demos.json"), JSON.stringify(catalog));
  await mkdir(join(source, "site", "demos", "unlisted"));
  await writeFile(join(source, "site", "demos", "unlisted", ".env"), "must not ship");
  return { source, demo, catalog, output: join(dir, "output") };
}

test("new catalog entries publish with nested assets; only public assets ship", async t => {
  const f = await fixture(t);
  const sha = "a".repeat(40);
  await buildPages(f.source, f.output, { sha, repository: "microsoft/voice-agent" });
  assert.deepEqual(await readFile(join(f.output, "demos", "new-demo", "sample.mp3")), await readFile(join(f.demo, "sample.mp3")));
  assert.deepEqual((await readdir(join(f.output, "demos"))).sort(), ["new-demo"]);
  assert.deepEqual((await readdir(join(f.output, "demos", "new-demo"))).sort(), ["index.html", "sample.mp3"]);
  assert.deepEqual((await readdir(join(f.output, "cost-lab"))).sort(), ["app.mjs", "calculator.mjs", "favicon.svg", "index.html", "prices.json", "styles.css"]);
  for (const path of ["index.html", "cost-lab/index.html"]) {
    const html = await readFile(join(f.output, path), "utf8");
    assert.ok(html.includes(`/commit/${sha}`));
    assert.ok(!html.includes(marker));
  }
});

test("LFS pointers fail the build instead of publishing broken audio", async t => {
  const f = await fixture(t);
  await writeFile(join(f.demo, "sample.mp3"), "version https://git-lfs.github.com/spec/v1\noid sha256:123\nsize 123\n");
  await assert.rejects(buildPages(f.source, f.output), /Unresolved Git LFS pointer/);
});

test("hidden files and unsupported assets fail publication", async t => {
  for (const name of [".env", "private.py"]) {
    await t.test(name, async t => {
      const f = await fixture(t);
      await writeFile(join(f.demo, name), "must not ship");
      await assert.rejects(buildPages(f.source, f.output), /Private or linked asset|Unsupported public asset/);
    });
  }
});

test("missing entry points and nonempty destinations are rejected", async t => {
  const f = await fixture(t);
  await rm(join(f.demo, "index.html"));
  await assert.rejects(buildPages(f.source, f.output), /ENOENT|index.html/);
  await assert.rejects(buildPages(f.source, f.output), /not empty/);
});

test("catalog rejects external/traversing URLs, duplicate ids, and clickable placeholders", async t => {
  const f = await fixture(t);
  for (const href of ["https://example.com/", "javascript:alert(1)", "./demos/../private/", "/demos/new-demo/"]) {
    assert.throws(() => validateCatalog([{ ...f.catalog[0], href }]), /local demo directory/);
  }
  assert.throws(() => validateCatalog([f.catalog[0], f.catalog[0]]), /duplicate/);
  assert.throws(() => validateCatalog([{ ...f.catalog[1], href: "./demos/later/" }]), /must not have a link/);
});

test("the real Pages artifact resolves every catalog route and recorded audio reference", async t => {
  const output = await mkdtemp(join(tmpdir(), "voice-agent-pages-real-"));
  t.after(() => rm(output, { recursive: true, force: true }));
  await buildPages(root, output);
  const catalog = JSON.parse(await readFile(join(output, "demos.json"), "utf8"));
  for (const demo of catalog.filter(demo => demo.status === "ready")) {
    await readFile(join(output, demo.href, "index.html"));
  }
  for (const slug of ["azure-realtime", "hd-voice"]) {
    const demoRoot = join(output, "demos", slug);
    const html = await readFile(join(demoRoot, "index.html"), "utf8");
    const manifest = JSON.parse(html.match(/^const MANIFEST = (.*);$/m)[1]);
    const paths = manifest.dialogs.flatMap(dialog => dialog.turns.map(turn => turn.audio));
    assert.equal(new Set(paths).size, paths.length);
    for (const path of paths) {
      assert.match(path, /^audio\/[a-z0-9_]+\/[a-z0-9_]+\.mp3$/);
      const bytes = await readFile(join(demoRoot, path));
      assert.ok(bytes.length > 1000, `Missing recording data: ${slug}/${path}`);
      assert.ok(!bytes.toString("utf8", 0, 80).includes("git-lfs.github.com"), `${slug}/${path}`);
    }
    assert.equal(manifest.voice_count, new Set(manifest.dialogs.map(dialog => dialog.voice)).size);
    assert.equal(manifest.dialog_count, manifest.dialogs.length);
    assert.ok(manifest.dialogs.every(dialog => dialog.turns.length === manifest.emotions.length));
  }
  const sttRoot = join(output, "demos", "stt");
  const sttHtml = await readFile(join(sttRoot, "index.html"), "utf8");
  const sttManifest = JSON.parse(sttHtml.match(/^const MANIFEST = (\{[\s\S]*?\n\});$/m)[1]);
  assert.ok(sttManifest.clips.length >= 8);
  for (const clip of sttManifest.clips) {
    assert.match(clip.audio, /^audio\/[a-z0-9_]+\.mp3$/);
    const bytes = await readFile(join(sttRoot, clip.audio));
    assert.ok(bytes.length > 1000, `Missing STT clip: ${clip.audio}`);
    assert.ok(!bytes.toString("utf8", 0, 80).includes("git-lfs.github.com"), `stt/${clip.audio}`);
  }
  const avatarRoot = join(output, "demos", "avatar");
  const avatarHtml = await readFile(join(avatarRoot, "index.html"), "utf8");
  const avatarManifest = JSON.parse(avatarHtml.match(/^const MANIFEST = (.*);$/m)[1]);
  const videoPaths = avatarManifest.dialogs.flatMap(dialog => dialog.turns.map(turn => turn.video));
  assert.equal(new Set(videoPaths).size, videoPaths.length);
  for (const path of videoPaths) {
    assert.match(path, /^video\/[a-z0-9_]+\/[a-z0-9_]+\.mp4$/);
    const bytes = await readFile(join(avatarRoot, path));
    assert.ok(bytes.length > 10000, `Missing avatar video data: ${path}`);
    assert.ok(!bytes.toString("utf8", 0, 80).includes("git-lfs.github.com"), `avatar/${path}`);
  }
  for (const dialog of avatarManifest.dialogs) {
    assert.match(dialog.poster, /^video\/[a-z0-9_]+\/poster\.jpg$/);
    assert.ok((await readFile(join(avatarRoot, dialog.poster))).length > 1000, `Missing poster: ${dialog.poster}`);
  }
  assert.ok(avatarManifest.dialogs.every(dialog => dialog.turns.length === avatarManifest.emotions.length));
  for (const asset of ["styles.css", "app.mjs", "catalog.mjs", "demos.json", "favicon.svg"]) {
    assert.ok((await readFile(join(output, asset))).length > 0);
  }
});
