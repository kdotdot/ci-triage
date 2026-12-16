import assert from "node:assert/strict";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { main } from "../src/cli.ts";
import { triage } from "../src/index.ts";

const request = {
  repo: "owner/name", ciProvider: "github-actions" as const, headSha: "abc",
  jobName: "check", log: "setup\r\nerror\r\n", previousAttempts: [],
};
const result = {
  cause: "type", action: "escalate", confidence: 0.9,
  evidence: [{ line: 2, text: "error" }], summary: "Type error",
  model: { name: "test", version: "1" }, latencyMs: 42,
};
const annotation = { cause: "build", action: "escalate", rootCause: null, evidenceLines: [2] };

test("selects a one-based sample, posts only the request and prints the reference", async t => {
  const datasets = await mkdtemp(join(tmpdir(), "triage-"));
  const old = process.env.DATASETS_DIR;
  process.env.DATASETS_DIR = datasets;
  t.after(async () => {
    if (old === undefined) delete process.env.DATASETS_DIR;
    else process.env.DATASETS_DIR = old;
    await rm(datasets, { recursive: true, force: true });
  });
  const root = join(datasets, "failed_gh_ci");
  for (const dir of ["logs", "annotations", "splits"]) await mkdir(join(root, dir), { recursive: true });
  const row = {
    ...request, id: "b", rawPath: "failed_gh_ci/logs/log.txt",
    annotationPath: "failed_gh_ci/annotations/b.json", retryHistory: ["retry"],
    log: "ignored", previousAttempts: ["ignored"],
  };
  await writeFile(join(root, "splits/train_manifest.jsonl"), `{"id":"a"}\n\n${JSON.stringify(row)}\n`);
  await writeFile(join(datasets, row.rawPath), request.log);
  await writeFile(join(datasets, row.annotationPath), JSON.stringify({
    sampleId: "b", reviewStatus: "verified", annotation,
  }));
  const stream = new ReadableStream({
    start(controller) {
      const bytes = new TextEncoder().encode(
        JSON.stringify({ compressedLog: "1 setup\n2 error de compilación" }) + "\n" +
        JSON.stringify({ result }) + "\n",
      );
      controller.enqueue(bytes.slice(0, 12));
      controller.enqueue(bytes.slice(12));
      controller.close();
    },
  });
  const post = t.mock.method(globalThis, "fetch", async () => new Response(stream, {
    headers: { "Content-Type": "application/x-ndjson; charset=utf-8" },
  }));
  const output = t.mock.method(console, "log", () => {});
  await main(["--split", "train", "--sample_n", "2"]);
  const [url, options] = post.mock.calls[0]!.arguments;
  assert.equal(url, "http://127.0.0.1:8000/v1/triage");
  assert.equal(options.method, "POST");
  assert.deepEqual(JSON.parse(options.body), request);
  assert.equal(options.headers.Accept, "application/x-ndjson");
  assert.deepEqual(output.mock.calls.map(call => call.arguments[0]), [
    "=== TriageRequest ===", JSON.stringify(request, null, 2),
    "\n=== Log comprimido ===", "1 setup\n2 error de compilación",
    "\n=== TriageResult ===", JSON.stringify(result, null, 2),
    "\n=== annotation ===", JSON.stringify(annotation, null, 2),
  ]);
  await assert.rejects(main(["--split", "train", "--sample_n", "3"]), /fuera de rango/);
  assert.equal(post.mock.callCount(), 1);
});

test("rejects invalid arguments before loading files", async () => {
  for (const args of [[], ["--split", "dev", "--sample_n", "1"], ["--split", "eval", "--sample_n", "0"]]) {
    await assert.rejects(main(args), /--sample_n/);
  }
});

test("escalates on timeout, HTTP errors or evidence absent from the log", async t => {
  const post = t.mock.method(globalThis, "fetch", async () => { throw new Error("timeout"); });
  assert.equal((await triage(request)).action, "escalate");
  post.mock.mockImplementation(async () => new Response(null, { status: 503 }));
  assert.equal((await triage(request)).model.name, "client-fallback");
  post.mock.mockImplementation(async () => Response.json({ ...result, evidence: [{ line: 2, text: "wrong" }] }));
  assert.equal((await triage(request)).model.name, "client-fallback");
});
