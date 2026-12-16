import { execFile } from "node:child_process";
import { readFile, realpath } from "node:fs/promises";
import { homedir } from "node:os";
import { join, resolve, sep } from "node:path";
import { parseArgs, promisify, stripVTControlCharacters } from "node:util";
import { z } from "zod";
import { annotationSchema, requestSchema, triage } from "./index.ts";

const usage = "npm --prefix client start -- --split train|eval --sample_n N [--open] (N empieza en 1)";

function datasetRoot() {
  const { DATASETS_DIR, ARTIFACTS_DIR, XDG_DATA_HOME, INIT_CWD } = process.env;
  const home = XDG_DATA_HOME || join(homedir(), ".local", "share");
  const artifacts = ARTIFACTS_DIR || join(home, "ci-triage");
  const dir = DATASETS_DIR || join(artifacts, "datasets");
  return resolve(INIT_CWD || process.cwd(), dir.replace(/^~(?=\/|$)/, homedir()), "failed_gh_ci");
}

async function samplePath(root: string, dir: "logs" | "annotations", path: string) {
  if (!path.startsWith(`failed_gh_ci/${dir}/`) || path.includes("\\") || path.split("/").includes("..")) {
    throw new Error(`Ruta no válida en el manifiesto: ${path}`);
  }
  const file = await realpath(join(root, path.slice("failed_gh_ci/".length)));
  if (!file.startsWith(join(root, dir) + sep)) throw new Error(`Ruta fuera de ${dir}`);
  return file;
}

export async function loadSample(split: "train" | "eval", number: number) {
  const root = await realpath(datasetRoot());
  const manifest = await readFile(join(root, "splits", `${split}_manifest.jsonl`), "utf8");
  const rows = manifest.split("\n").filter(line => line.trim());
  const row = rows[number - 1];
  if (!row) throw new Error(`--sample_n fuera de rango para ${split} (1–${rows.length})`);
  const sample = requestSchema.pick({ repo: true, ciProvider: true, headSha: true, jobName: true })
    .extend({ id: z.string().min(1), rawPath: z.string(), annotationPath: z.string() })
    .parse(JSON.parse(row));
  const logPath = await samplePath(root, "logs", sample.rawPath);
  const annotationPath = await samplePath(root, "annotations", sample.annotationPath);
  const record = z.object({
    sampleId: z.literal(sample.id),
    reviewStatus: z.enum(["unreviewed", "verified", "corrected"]),
    annotation: annotationSchema,
  }).parse(JSON.parse(await readFile(annotationPath, "utf8")));

  // GitHub retryHistory is not a history of triage decisions.
  const { repo, ciProvider, headSha, jobName } = sample;
  const request = requestSchema.parse({
    repo, ciProvider, headSha, jobName, log: await readFile(logPath, "utf8"), previousAttempts: [],
  });
  return { request, logPath, annotation: record.annotation };
}

export async function openLog(path: string) {
  const run = promisify(execFile);
  switch (process.platform) {
    case "darwin": await run("open", ["-t", path]); break;
    case "win32": await run("rundll32.exe", ["url.dll,FileProtocolHandler", path]); break;
    default: await run("xdg-open", [path]);
  }
}

export async function main(args: string[]) {
  const { values } = parseArgs({
    args,
    options: {
      split: { type: "string" }, sample_n: { type: "string" },
      open: { type: "boolean" }, help: { type: "boolean", short: "h" },
    },
  });
  if (values.help) return console.log(usage);
  const { split, sample_n } = values;
  if ((split !== "train" && split !== "eval") || !sample_n || !/^[1-9]\d*$/.test(sample_n)) {
    throw new Error(usage);
  }
  const { request, annotation, logPath } = await loadSample(split, Number(sample_n));
  console.log("=== TriageRequest ===");
  console.log(JSON.stringify(request, null, 2));
  console.log("\n=== Log comprimido ===");
  let displayed = false;
  const result = await triage(request, log => {
    displayed = true;
    console.log(stripVTControlCharacters(log) || "(sin líneas seleccionadas)");
  });
  if (!displayed) console.log("(log comprimido no disponible)");
  console.log("\n=== TriageResult ===");
  console.log(JSON.stringify(result, null, 2));
  console.log("\n=== annotation ===");
  console.log(JSON.stringify(annotation, null, 2));
  if (result.model.name === "client-fallback") process.exitCode = 1;
  if (values.open) await openLog(logPath);
}

if (import.meta.main) {
  main(process.argv.slice(2)).catch(error => {
    console.error(error.message);
    process.exitCode = 1;
  });
}
