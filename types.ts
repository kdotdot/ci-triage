// V---------- ENUNCIADO  ----------V 

export type Cause =
  | "flaky"     // el mismo código pasa en otro intento
  | "lint"      // formato o reglas de estilo
  | "type"      // errores del compilador o del type checker
  | "test"      // un test falla por un error real del código
  | "build"     // dependencias, compilación o empaquetado
  | "infra"     // runner, red, cuotas, servicios externos del CI
  | "unknown";

export type Action =
  | "retry"        // relanzar el CI sin cambios
  | "local-fix"    // corrección mecánica, sin agente
  | "escalate"     // llamar al agente con el resumen
  | "needs-human"; // parar y avisar a una persona

export interface TriageRequest {
  repo: string;                   // "owner/name"
  ciProvider: "github-actions";
  headSha: string;
  jobName: string;
  log: string;                    // log completo; puede tener varios MB
  previousAttempts: { headSha: string; cause: Cause; action: Action }[];
}

export interface TriageResult {
  cause: Cause;
  action: Action;
  confidence: number;             // 0..1
  evidence: { line: number; text: string }[]; // máximo 20 líneas
  summary: string;                // máximo 500 caracteres
  model: { name: string; version: string };
  latencyMs: number;
}

export interface CiTriagePort {
  triage(request: TriageRequest): Promise<TriageResult>;
}

// ^---------- ENUNCIADO  ----------^

export interface FailureAnnotation {
    cause: Cause; // Causa de fallo primaria
    action: Action; // Accion propuesta
    rootCause: string | null; // Descripcion concisa del problema identificado o NULL cuando la razon no se puede establecer
    evidenceLines: number[]; // Lineas dentro del log completo que determinan la causa. Maximum 20, unique and sorted.
}

export interface AnnotationRecord {
    schemaVersion: string;
    sampleId: string;
    annotation: FailureAnnotation;
    createdAt: string;
    modelName: string | null;
    promptVersion: string | null;
    reviewStatus:
        | "unreviewed" // Etiqueta generada por el profesor y todavía no revisada.
        | "verified" // Un humano ha comprobado y aceptado la etiqueta.
        | "corrected" // Un humano ha modificado alguno de los atributos de la etiqueta.
        | "rejected"; // La anotación no puede utilizarse como referencia fiable.
}