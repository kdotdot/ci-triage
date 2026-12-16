import { z } from "zod";

export const VERSION = "0.1.0";

const cause = z.enum(["flaky", "lint", "type", "test", "build", "infra", "unknown"]);
const action = z.enum(["retry", "local-fix", "escalate", "needs-human"]);

export const requestSchema = z.object({
  repo: z.string(),
  ciProvider: z.literal("github-actions"),
  headSha: z.string(),
  jobName: z.string(),
  log: z.string(),
  previousAttempts: z.array(z.object({ headSha: z.string(), cause, action })),
});

export const annotationSchema = z.object({
  cause, action,
  rootCause: z.string().nullable(),
  evidenceLines: z.array(z.int().positive()).max(20),
});

const resultSchema = z.object({
  cause, action,
  confidence: z.number().min(0).max(1),
  evidence: z.array(z.object({ line: z.int().positive(), text: z.string() })).max(20),
  summary: z.string().refine(text => [...text].length <= 500),
  model: z.object({ name: z.string(), version: z.string() }),
  latencyMs: z.number().nonnegative(),
});

export type TriageRequest = z.infer<typeof requestSchema>;
export type TriageResult = z.infer<typeof resultSchema>;

type LogHandler = (log: string) => void;

async function readResult(response: Response, onCompressed?: LogHandler) {
  if (!response.headers.get("content-type")?.startsWith("application/x-ndjson")) {
    return resultSchema.parse(await response.json());
  }
  if (!response.body) throw new Error("Respuesta vacía");
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let pending = "";
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) throw new Error("Falta TriageResult");
      pending += value;
      let end;
      while ((end = pending.indexOf("\n")) !== -1) {
        const event = JSON.parse(pending.slice(0, end));
        pending = pending.slice(end + 1);
        if ("result" in event) return resultSchema.parse(event.result);
        onCompressed?.(z.string().parse(event.compressedLog));
      }
    }
  } finally {
    await reader.cancel().catch(() => {});
  }
}

export async function triage(request: TriageRequest, onCompressed?: LogHandler): Promise<TriageResult> {
  const start = performance.now();
  try {
    const response = await fetch("http://127.0.0.1:8000/v1/triage", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: onCompressed ? "application/x-ndjson" : "application/json",
      },
      body: JSON.stringify(requestSchema.parse(request)),
      signal: AbortSignal.timeout(10_000),
      redirect: "error",
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const result = await readResult(response, onCompressed);
    const lines = request.log.split(/\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]/);
    if (lines.at(-1) === "") lines.pop();
    if (result.evidence.some(({ line, text }) => lines[line - 1] !== text)) {
      throw new Error("La evidencia no coincide con el log");
    }
    return result;
  } catch (error) {
    const reason = error instanceof Error ? error.message : String(error);
    return {
      cause: "unknown", action: "escalate", confidence: 0, evidence: [],
      summary: `Error de triage: ${reason}`.slice(0, 500),
      model: { name: "client-fallback", version: VERSION },
      latencyMs: performance.now() - start,
    };
  }
}
