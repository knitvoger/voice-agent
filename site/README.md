# Voice Agent demo collection

The GitHub Pages home at **https://microsoft.github.io/voice-agent/** is a
catalog of static demos. The same deployment publishes:

| Route | Content |
| --- | --- |
| `/voice-agent/` | This demo collection |
| `/voice-agent/demos/stt/` | Latest STT showcase (MAI-Transcribe-2.5 & Azure LLM Speech, streaming & non-streaming) |
| `/voice-agent/demos/azure-realtime/` | Recorded Azure Realtime / Mini voice showcase |
| `/voice-agent/demos/hd-voice/` | Recorded Azure HD V3 (`DragonHDV3Neural`) expressive voice showcase |
| `/voice-agent/demos/avatar/` | Recorded Azure Photo Avatar (`vasa-2`) expressive video showcase |
| `/voice-agent/cost-lab/` | Existing Cost Lab from `tools/cost_calculator` (direct URL; not listed in the demo collection) |

The old root URL now opens the collection; update direct calculator bookmarks
to `/voice-agent/cost-lab/`.

## Add a static demo

1. Put the self-contained page in `site/demos/<slug>/index.html`, with its
   public assets in the same folder. Use a lowercase, hyphen-separated slug.
   Use relative asset URLs, not `/audio/...` or local filesystem paths.
   A link to `../../` returns to the collection.
2. Add an entry to `site/demos.json`, or change a coming-soon entry to `ready`:

   ```json
   {
     "id": "my-demo",
     "title": "My voice demo",
     "category": "Listen",
     "description": "Explain what visitors can try.",
     "note": "Explain recording provenance or any access requirements.",
     "status": "ready",
     "href": "./demos/my-demo/",
     "action": "Open the demo"
   }
   ```

   A `coming-soon` entry has no `href` or `action`. Its folder is not published.
   You do not need to change the home page or deployment workflow for a new demo.
3. Keep only publishable assets in the demo folder. The build accepts HTML,
   CSS, JavaScript, JSON, SVG, PNG, JPEG, WebP, GIF, ICO, WOFF/WOFF2, and the
   media formats below. It omits each demo's `README.md` and rejects hidden
   files, symlinks, and unsupported file types. Unregistered demo folders are
   not copied. These checks are not a secret scanner: review all content before
   publishing. Never include credentials, private endpoints, customer recordings,
   internal traces, or personal information.
4. Use **Git LFS for media**. `.gitattributes` tracks MP3, WAV, OGG, M4A, FLAC,
   AAC, OPUS, MP4, and WebM below `site/demos/`.

   ```powershell
   git lfs install --local
   git add .gitattributes site/demos/my-demo site/demos.json
   git lfs status
   git lfs ls-files
   ```

   Inspect the staged files before committing. Use lowercase extensions. Normal
   `git push` uploads the LFS objects; do not bypass the LFS hook. Publishing and
   downloads are subject to the repository's Git LFS storage/bandwidth allowance.

## Preview and check

Node.js 20+ and Git LFS are required. From the repository root:

```powershell
git lfs pull
node --test scripts/build-pages.test.mjs tools/cost_calculator/calculator.test.mjs tools/cost_calculator/server.test.mjs
$preview = Join-Path ([IO.Path]::GetTempPath()) ("voice-agent-pages-" + [guid]::NewGuid())
node scripts/build-pages.mjs $preview
python -m http.server 8097 --bind 127.0.0.1 --directory $preview
```

Open `http://127.0.0.1:8097/`. The output directory must be empty; the builder
never deletes an existing directory. Serve the staged output rather than opening
the collection as `file://`, because it fetches the catalog.

## Deployment

[Voice Agent demos Pages](../.github/workflows/cost-calculator-pages.yml)
validates PR changes and deploys only from `main`. Merge the PR to publish;
a branch preview or an open PR does **not** update the public site.
Manual dispatch from `main` can republish the current site.

Both checkout steps use `lfs: true`. The builder rejects unresolved LFS pointers,
and the Pages artifact contains actual media bytes, not pointer files or links
to Git LFS endpoints. The artifact contains only the collection assets, the
six Cost Lab browser assets, and registered ready demos. Local servers, tests,
source documentation, and unlisted demos are excluded.

The home page and Cost Lab footers link to the deployed commit. Local builds
show `Local preview (not deployed)`.

## Azure Realtime showcase provenance

The imported showcase contains 34 native voices, 36 dialogs (including English
and Hindi recordings for Diya and Meera), and eight emotions per dialog:
288 prerecorded MP3 clips, about 42 MB. Audio was generated with
`azure-realtime-mini` using fictional call-center scripts and official native
voices, not customer recordings. The page makes no live Azure requests and
requires no microphone or credentials. Its title describes the Realtime / Mini
voice showcase; the recording disclosure identifies the model actually used.

The public export contains only the page and MP3 clips. Internal session IDs,
latency measurements, runtime endpoints, and per-session metadata were removed
before import. No internal service code is part of this sample.

## Azure HD V3 showcase provenance

The imported HD Voice showcase contains 19 `DragonHDV3Neural` voices across
8 languages / 9 locales (including 8 new HDV3 personas featured first) and
eight emotions per voice: 152 prerecorded MP3 clips, about 19.5 MB. Audio was
generated via Azure AI Voice Live (`gpt-4.1` + official `DragonHDV3Neural`
voices with Expressive Mode) using fictional call-center scripts, not customer
recordings. The page makes no live Azure requests and requires no microphone or
credentials. Internal session IDs, latency measurements, runtime endpoints, and
per-session metadata were removed before import.

## Azure VASA-2 Avatar showcase provenance

The imported Avatar showcase contains 4 official prebuilt VASA-2 photo avatars
(`leonie/business`, `leonie/casual`, `george`, `marcel`) across 5 pairings in
4 languages and eight emotions each: 40 prerecorded 512×512 H.264 + AAC MP4
clips (~28.2 MB) and 5 JPEG portrait posters. Media was synthetically generated
via Azure AI Voice Live Photo Avatar (`vasa-2` preview) driven by DragonHD V3
Expressive Mode and Azure Realtime Mini using fictional call-center scripts,
not customer recordings. The page makes no live Azure requests and requires no
camera, microphone, or credentials. Internal session IDs, latency measurements,
runtime endpoints, and per-session metadata were removed before import.
