# ===== ONLY EDIT THIS LINE =====
$root = "D:\files\naveed\Masters\SE idk\Advance software eenginerring\assignment\assignment 3\v1"
# ===============================

New-Item -ItemType Directory -Force -Path $root | Out-Null

$utf8 = New-Object System.Text.UTF8Encoding($false)
function Write-File($relPath, $content) {
    $full = Join-Path $root $relPath
    [System.IO.File]::WriteAllText($full, $content, $utf8)
    Write-Host "Created: $relPath" -ForegroundColor Green
}

# 1. Folders
foreach ($f in @("stitch","agent","data","outputs","outputs\default","outputs\wcag","outputs\wcag_fault","outputs\charts","outputs\diagrams")) {
    New-Item -ItemType Directory -Force -Path (Join-Path $root $f) | Out-Null
}

# 2. .gitignore
Write-File ".gitignore" @'
.env
venv/
node_modules/
__pycache__/
*.zip
*.tmp
.ipynb_checkpoints/
'@

# 3. .env template
Write-File ".env" @'
GOOGLE_API_KEY=your_gemini_key_here
STITCH_API_KEY=your_stitch_key_here
'@

# 4. requirements.txt
Write-File "requirements.txt" @'
langgraph
langchain
langchain-core
langchain-google-genai
pandas
openpyxl
beautifulsoup4
matplotlib
python-dotenv
pillow
'@

# 5. Stitch batch generator (rewritten, no old paths)
Write-File "stitch\test-sdk.ts" @'
/**
 * Stitch SDK batch generator.
 *
 * Usage (run from the stitch/ folder):
 *   npx tsx test-sdk.ts [DESKTOP|MOBILE|TABLET|AGNOSTIC]
 *
 * Environment variables (all optional):
 *   STITCH_API_KEY          (required, normally read from ../.env)
 *   STITCH_INPUT_EXCEL      default: ../data/default_prompts.xlsx
 *   STITCH_OUTPUT_DIR       default: ../outputs/default
 *   STITCH_PROMPT_START     1-based prompt number to start from
 *   STITCH_PROMPT_LIMIT     how many prompts to run
 *   STITCH_PROJECT_TITLE
 *   STITCH_REQUEST_TIMEOUT_MS
 */

import dotenv from "dotenv";
import path from "node:path";
dotenv.config({ path: path.resolve(process.cwd(), "../.env") });
dotenv.config(); // fallback: .env in the current folder

import XLSX from "xlsx";
import JSZip from "jszip";
import fs from "node:fs/promises";
import { Stitch, StitchToolClient } from "@google/stitch-sdk";

// ============================================================
// CONFIGURATION
// ============================================================

const INPUT_EXCEL_PATH = path.resolve(
  process.env.STITCH_INPUT_EXCEL ?? "../data/default_prompts.xlsx",
);
const OUTPUT_FOLDER_PATH = path.resolve(
  process.env.STITCH_OUTPUT_DIR ?? "../outputs/default",
);

const PROMPT_COLUMN = 2; // 1 = A, 2 = B, ...
const DEFAULT_DEVICE = "DESKTOP";

const CONCURRENCY = 1;
const MAX_ATTEMPTS = 3;
const GENERATE_TIMEOUT_MS = Number(process.env.STITCH_REQUEST_TIMEOUT_MS ?? "900000");
const DOWNLOAD_TIMEOUT_MS = 60_000;
const ASSET_CONCURRENCY = 6;
const MAX_ASSETS_PER_SCREEN = 200;

const NO_QUESTIONS =
  "Do not ask any clarifying questions. Make all reasonable design decisions " +
  "yourself (layout, colors, typography, sample content, and components) and " +
  "generate the complete screen immediately.\n\n";

const API_KEY = process.env.STITCH_API_KEY;

// ============================================================
// TYPES AND DEVICE
// ============================================================

type Device = "DESKTOP" | "MOBILE" | "TABLET" | "AGNOSTIC";
const VALID_DEVICES: Device[] = ["DESKTOP", "MOBILE", "TABLET", "AGNOSTIC"];

const DEVICE_ARG = (process.argv[2] ?? DEFAULT_DEVICE).toUpperCase();
if (!VALID_DEVICES.includes(DEVICE_ARG as Device)) {
  throw new Error(`Invalid device "${process.argv[2]}". Use DESKTOP, MOBILE, TABLET, or AGNOSTIC.`);
}
const DEVICE = DEVICE_ARG as Device;

interface Entry {
  index: number;
  name: string;
  prompt: string;
  status: "ok" | "failed";
  screenId?: string;
  seconds: number;
  files: string[];
  warnings: string[];
  error?: string;
}

// ============================================================
// SMALL HELPERS
// ============================================================

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const errMsg = (e: unknown) => (e instanceof Error ? e.message : String(e));

const slug = (s: string) =>
  s.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40) || "prompt";

const preview = (b: Buffer) => b.subarray(0, 120).toString("utf8").replace(/\s+/g, " ");

async function writeAtomic(target: string, data: Buffer | string) {
  const tmp = `${target}.${process.pid}.${Math.random().toString(36).slice(2)}.tmp`;
  await fs.writeFile(tmp, data);
  for (let attempt = 0; ; attempt++) {
    try {
      await fs.rename(tmp, target);
      return;
    } catch (e: any) {
      if (attempt >= 4 || !["EPERM", "EBUSY", "EACCES"].includes(e.code)) throw e;
      await sleep(200 * (attempt + 1));
    }
  }
}

async function runPool<T>(
  items: T[],
  limit: number,
  worker: (item: T, index: number) => Promise<void>,
) {
  let next = 0;
  const runners = Array.from({ length: Math.min(limit, items.length) }, async () => {
    while (true) {
      const i = next++;
      if (i >= items.length) return;
      await worker(items[i], i);
    }
  });
  await Promise.all(runners);
}

// ============================================================
// READ PROMPTS
// ============================================================

function readPrompts(file: string): string[] {
  const workbook = XLSX.readFile(file);
  const sheetName = workbook.SheetNames[0];
  if (!sheetName) throw new Error("The Excel file has no sheets.");

  const rows = XLSX.utils.sheet_to_json<any[]>(workbook.Sheets[sheetName], {
    header: 1,
    blankrows: false,
  });

  const prompts = rows
    .map((row) => String(row?.[PROMPT_COLUMN - 1] ?? "").trim())
    .filter(Boolean);

  if (prompts.length && /^prompts?$/i.test(prompts[0])) prompts.shift();
  if (prompts.length === 0) throw new Error(`No prompts found in column ${PROMPT_COLUMN}.`);
  return prompts;
}

// ============================================================
// DOWNLOADING AND PAYLOAD VALIDATION
// ============================================================

async function httpGet(
  url: string,
  headers: Record<string, string> = {},
): Promise<{ buf: Buffer; mime: string }> {
  const res = await fetch(url, {
    headers: { "User-Agent": "Mozilla/5.0", ...headers },
    redirect: "follow",
    signal: AbortSignal.timeout(DOWNLOAD_TIMEOUT_MS),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status} for ${url}`);
  return {
    buf: Buffer.from(await res.arrayBuffer()),
    mime: res.headers.get("content-type") ?? "",
  };
}

function unwrapPayload(buf: Buffer, mime: string): { buf: Buffer; mime: string } {
  const start = buf.toString("utf8", 0, Math.min(buf.length, 64)).trimStart();
  if (start.startsWith("{")) {
    try {
      const data = JSON.parse(buf.toString("utf8")) as {
        dataString?: string;
        imageMetadata?: { mimeType?: string };
        htmlMetadata?: { mimeType?: string };
      };
      if (typeof data.dataString === "string") {
        return {
          buf: Buffer.from(data.dataString, "base64"),
          mime: data.imageMetadata?.mimeType ?? data.htmlMetadata?.mimeType ?? mime,
        };
      }
    } catch {
      // Not a wrapper; treat as raw bytes.
    }
  }
  return { buf, mime };
}

async function downloadStitchFile(url: string) {
  const isGoogleApi = new URL(url).hostname.endsWith("googleapis.com");
  let res: { buf: Buffer; mime: string };
  try {
    res = await httpGet(url);
  } catch (e) {
    if (!(isGoogleApi && API_KEY && /HTTP 40[13]/.test(errMsg(e)))) throw e;
    res = await httpGet(url, { "x-goog-api-key": API_KEY });
  }
  return unwrapPayload(res.buf, res.mime);
}

function sniffImage(b: Buffer): { ext: string } | null {
  if (b.length >= 8 && b.readUInt32BE(0) === 0x89504e47) return { ext: "png" };
  if (b.length >= 3 && b[0] === 0xff && b[1] === 0xd8 && b[2] === 0xff) return { ext: "jpg" };
  if (b.length >= 12 && b.toString("ascii", 0, 4) === "RIFF" && b.toString("ascii", 8, 12) === "WEBP") {
    return { ext: "webp" };
  }
  if (b.length >= 4 && b.toString("ascii", 0, 4) === "GIF8") return { ext: "gif" };
  return null;
}

function looksLikeHtml(b: Buffer): boolean {
  const head = b.subarray(0, 4096).toString("utf8").replace(/^\uFEFF/, "").trimStart();
  return /^<!doctype html|<html[\s>]/i.test(head);
}

// ============================================================
// SITE ZIP (HTML + CSS + images + fonts)
// ============================================================

const HTML_REF = /\b(?:src|href)\s*=\s*(?<q>["'])(?<val>.*?)\k<q>/gi;
const CSS_URL_REF = /url\(\s*(?<q>["']?)(?<val>[^"')]+?)\k<q>\s*\)/gi;
const CSS_IMPORT_REF = /@import\s+(?:url\(\s*)?(?<q>["'])(?<val>.*?)\k<q>/gi;

function resolveRef(raw: string, base: string): string | null {
  const v = raw.trim();
  if (!v || /^(data:|#|mailto:|tel:|javascript:|about:|blob:)/i.test(v)) return null;
  try {
    const u = new URL(v, base);
    if (u.protocol !== "http:" && u.protocol !== "https:") return null;
    u.hash = "";
    return u.href;
  } catch {
    return null;
  }
}

function collectReferences(text: string, pattern: RegExp, base: string): string[] {
  const out: string[] = [];
  for (const m of text.matchAll(pattern)) {
    const abs = resolveRef(m.groups?.val ?? "", base);
    if (abs) out.push(abs);
  }
  return out;
}

function rewriteReferences(
  text: string,
  pattern: RegExp,
  base: string,
  lookup: (absUrl: string) => string | undefined,
): string {
  return text.replace(pattern, (match: string, ...rest: any[]) => {
    const raw = (rest[rest.length - 1] as { val?: string })?.val;
    if (!raw) return match;
    const abs = resolveRef(raw, base);
    const local = abs ? lookup(abs) : undefined;
    return local ? match.replace(raw, local) : match;
  });
}

function extFor(url: string, mime: string, buf: Buffer): string {
  const img = sniffImage(buf);
  if (img) return img.ext;

  const fromUrl = new URL(url).pathname.match(/\.([a-z0-9]{2,5})$/i)?.[1]?.toLowerCase();
  if (fromUrl) return fromUrl;

  const m = mime.split(";")[0].trim().toLowerCase();
  const map: Record<string, string> = {
    "text/css": "css",
    "text/javascript": "js",
    "application/javascript": "js",
    "image/svg+xml": "svg",
    "font/woff2": "woff2",
    "font/woff": "woff",
    "font/ttf": "ttf",
  };
  return map[m] ?? "bin";
}

async function buildSiteZip(
  html: string,
  pageUrl: string,
): Promise<{ zip: Buffer; warnings: string[] }> {
  const warnings: string[] = [];
  const seen = new Set<string>();
  const queue: string[] = [];
  const files = new Map<string, Buffer>();
  const names = new Map<string, string>();
  const cssUrls = new Set<string>();

  const enqueue = (abs: string) => {
    if (!seen.has(abs) && seen.size < MAX_ASSETS_PER_SCREEN) {
      seen.add(abs);
      queue.push(abs);
    }
  };

  for (const pattern of [HTML_REF, CSS_URL_REF]) {
    collectReferences(html, pattern, pageUrl).forEach(enqueue);
  }

  let n = 0;
  while (queue.length > 0) {
    const batch = queue.splice(0, ASSET_CONCURRENCY);
    const results = await Promise.allSettled(batch.map((u) => httpGet(u)));

    results.forEach((r, i) => {
      const abs = batch[i];
      if (r.status === "rejected") {
        warnings.push(`${abs}: ${errMsg(r.reason)}`);
        return;
      }
      const { buf, mime } = r.value;
      const ext = extFor(abs, mime, buf);
      const filename = `asset_${String(++n).padStart(3, "0")}.${ext}`;
      files.set(abs, buf);
      names.set(abs, filename);

      const isCss = mime.includes("text/css") || new URL(abs).pathname.endsWith(".css");
      if (isCss) {
        cssUrls.add(abs);
        const text = buf.toString("utf8");
        collectReferences(text, CSS_URL_REF, abs).forEach(enqueue);
        collectReferences(text, CSS_IMPORT_REF, abs).forEach(enqueue);
      }
    });
  }

  const lookupFromHtml = (abs: string) =>
    names.has(abs) ? `assets/${names.get(abs)}` : undefined;
  const lookupFromCss = (abs: string) => names.get(abs);

  const zip = new JSZip();

  const rewrittenHtml = rewriteReferences(
    rewriteReferences(html, HTML_REF, pageUrl, lookupFromHtml),
    CSS_URL_REF,
    pageUrl,
    lookupFromHtml,
  );
  zip.file("index.html", rewrittenHtml);

  for (const [abs, buf] of files) {
    let out = buf;
    if (cssUrls.has(abs)) {
      let text = buf.toString("utf8");
      text = rewriteReferences(text, CSS_URL_REF, abs, lookupFromCss);
      text = rewriteReferences(text, CSS_IMPORT_REF, abs, lookupFromCss);
      out = Buffer.from(text, "utf8");
    }
    zip.file(`assets/${names.get(abs)}`, out);
  }

  if (warnings.length) zip.file("_warnings.txt", warnings.join("\n"));

  const zipBuf = await zip.generateAsync({ type: "nodebuffer", compression: "DEFLATE" });
  return { zip: zipBuf, warnings };
}

// ============================================================
// GENERATION WITH RETRY
// ============================================================

async function generateWithRetry(projectId: string, prompt: string, device: Device) {
  let lastError: unknown;

  for (let attempt = 1; attempt <= MAX_ATTEMPTS; attempt++) {
    try {
      const sdk = new Stitch(
        new StitchToolClient({ apiKey: API_KEY, timeout: GENERATE_TIMEOUT_MS }),
      );
      return await sdk.project(projectId).generate(prompt, device);
    } catch (e) {
      lastError = e;
      if (attempt < MAX_ATTEMPTS) {
        console.warn(`    attempt ${attempt} failed (${errMsg(e)}); retrying...`);
        await sleep(3000 * attempt);
      }
    }
  }
  throw lastError;
}

// ============================================================
// PROCESS ONE PROMPT
// ============================================================

async function processPrompt(projectId: string, prompt: string, index: number): Promise<Entry> {
  const name = `${String(index).padStart(2, "0")}_${slug(prompt)}`;
  const entry: Entry = {
    index,
    name,
    prompt,
    status: "failed",
    seconds: 0,
    files: [],
    warnings: [],
  };
  const t0 = Date.now();

  try {
    const screen = await generateWithRetry(projectId, NO_QUESTIONS + prompt, DEVICE);
    entry.screenId = screen.id;

    // 1. Screenshot
    const imgRes = await downloadStitchFile(await screen.getImage());
    const img = sniffImage(imgRes.buf);
    if (!img) {
      await writeAtomic(path.join(OUTPUT_FOLDER_PATH, `${name}.debug.bin`), imgRes.buf);
      throw new Error(`Screenshot is not an image (starts with: ${preview(imgRes.buf)})`);
    }
    const imageFile = `${name}.${img.ext}`;
    await writeAtomic(path.join(OUTPUT_FOLDER_PATH, imageFile), imgRes.buf);
    entry.files.push(imageFile);

    // 2. HTML
    const htmlRes = await downloadStitchFile(await screen.getHtml());
    if (!looksLikeHtml(htmlRes.buf)) {
      await writeAtomic(path.join(OUTPUT_FOLDER_PATH, `${name}.debug.bin`), htmlRes.buf);
      throw new Error(`HTML download is not HTML (starts with: ${preview(htmlRes.buf)})`);
    }
    const html = htmlRes.buf.toString("utf8").replace(/^\uFEFF/, "");
    if (!/<\/html\s*>/i.test(html)) {
      entry.warnings.push("HTML has no closing </html> tag; it may be truncated.");
    }

    const htmlFile = `${name}.html`;
    await writeAtomic(path.join(OUTPUT_FOLDER_PATH, htmlFile), html);
    entry.files.push(htmlFile);

    // 3. Full site zip
    const pageUrl = `https://stitch.local/${name}.html`;
    const site = await buildSiteZip(html, pageUrl);
    const zipFile = `${name}_site.zip`;
    await writeAtomic(path.join(OUTPUT_FOLDER_PATH, zipFile), site.zip);
    entry.files.push(zipFile);
    entry.warnings.push(...site.warnings.map((w) => `asset: ${w}`));

    entry.status = "ok";
  } catch (e) {
    entry.error = errMsg(e);
  }

  entry.seconds = Math.round((Date.now() - t0) / 1000);
  return entry;
}

// ============================================================
// MAIN
// ============================================================

async function main() {
  if (!API_KEY) throw new Error("STITCH_API_KEY is not set (check the .env file in the project root).");

  let prompts = readPrompts(INPUT_EXCEL_PATH);

  // File numbers follow the position in the Excel file, even when resuming.
  let startIndex = 1;
  if (process.env.STITCH_PROMPT_START) {
    const start = Number(process.env.STITCH_PROMPT_START);
    if (!Number.isInteger(start) || start < 1) throw new Error("STITCH_PROMPT_START must be a positive integer.");
    startIndex = start;
    prompts = prompts.slice(start - 1);
  }
  if (process.env.STITCH_PROMPT_LIMIT) {
    const limit = Number(process.env.STITCH_PROMPT_LIMIT);
    if (!Number.isInteger(limit) || limit < 1) throw new Error("STITCH_PROMPT_LIMIT must be a positive integer.");
    prompts = prompts.slice(0, limit);
  }

  console.log("\n========================================");
  console.log("        STITCH SDK BATCH GENERATOR");
  console.log("========================================");
  console.log(`Prompts: ${prompts.length} | Device: ${DEVICE} | Concurrency: ${CONCURRENCY}`);
  console.log(`Input:  ${INPUT_EXCEL_PATH}`);
  console.log(`Output: ${OUTPUT_FOLDER_PATH}`);
  console.log("========================================\n");

  await fs.mkdir(OUTPUT_FOLDER_PATH, { recursive: true });

  // Keep earlier results so a partial run does not erase report.json
  const reportPath = path.join(OUTPUT_FOLDER_PATH, "report.json");
  const byIndex = new Map<number, Entry>();
  try {
    const old = JSON.parse(await fs.readFile(reportPath, "utf8")) as Entry[];
    old.forEach((e) => byIndex.set(e.index, e));
  } catch {
    // no previous report
  }

  const projectTitle =
    process.env.STITCH_PROJECT_TITLE ?? `Stitch Batch ${new Date().toISOString().replace(/[:.]/g, "-")}`;

  const sdk = new Stitch(new StitchToolClient({ apiKey: API_KEY, timeout: GENERATE_TIMEOUT_MS }));
  const project = await sdk.createProject(projectTitle);
  console.log(`Created project: ${project.id}\n`);

  const results: Entry[] = [];
  let finished = 0;

  await runPool(prompts, CONCURRENCY, async (prompt, i) => {
    const number = startIndex + i;
    console.log(`[start ${i + 1}/${prompts.length}] #${number} ${prompt.slice(0, 70)}...`);
    const entry = await processPrompt(project.id, prompt, number);
    results.push(entry);
    byIndex.set(entry.index, entry);
    finished++;

    if (entry.status === "ok") {
      console.log(`[done  ${finished}/${prompts.length}] OK ${entry.name} (${entry.seconds}s)`);
    } else {
      console.error(`[done  ${finished}/${prompts.length}] FAIL ${entry.name}: ${entry.error}`);
    }

    const sorted = [...byIndex.values()].sort((a, b) => a.index - b.index);
    await writeAtomic(reportPath, JSON.stringify(sorted, null, 2));
  });

  const ok = results.filter((r) => r.status === "ok").length;
  const failed = results.length - ok;

  console.log("\n========================================");
  console.table(
    results.map((r) => ({
      "#": r.index,
      status: r.status.toUpperCase(),
      files: r.files.length,
      warnings: r.warnings.length,
      seconds: r.seconds,
    })),
  );
  console.log(`Total: ${results.length} | OK: ${ok} | Failed: ${failed}`);
  console.log(`Saved in: ${OUTPUT_FOLDER_PATH}`);
  console.log("========================================");

  process.exitCode = failed > 0 ? 1 : 0;
}

main().catch((e) => {
  console.error("\nFATAL ERROR:");
  console.error(e);
  process.exit(1);
});
'@

# 6. README placeholder
Write-File "README.md" @'
# UI Generation and Accessibility Audit Agent (LangGraph)

README will be completed later.
'@

Write-Host "`nDone. Project created at: $root" -ForegroundColor Cyan
Get-ChildItem -Path $root -Recurse | Select-Object FullName
Set-Location $root