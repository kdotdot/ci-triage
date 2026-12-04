# Prueba técnica 540: triage local de CI rojo

**Uso de IA:** permitido y esperado.

---

## 1. Contexto

Cuando el CI de un pull request falla, un agente de IA con un modelo frontera lee el log completo, busca la causa e intenta corregirla.

Este proceso tiene dos problemas:

1. **Coste.** Muchos fallos no necesitan un modelo frontera. Un test inestable (flaky) necesita un reintento. Un error de formato necesita un formateador.
2. **Contexto.** Los logs de CI son largos. El agente gasta muchos tokens en leer líneas que no aportan nada.

Queremos un paso previo que usa un **modelo local**. Este paso lee el log y decide qué hacer antes de llamar al agente.

## 2. Objetivo

Construye `ci-triage`, un componente que recibe un log de CI fallido y devuelve una decisión estructurada.

El componente tiene que responder a dos preguntas:

1. ¿Qué causa tiene el fallo?
2. ¿Qué acción hay que tomar?

Si la decisión es escalar al agente, el componente también entrega un resumen corto con las líneas importantes del log. Así, el agente no lee el log completo.

La pregunta central de la prueba es esta: **¿un modelo local, con algún tipo de ajuste, quita suficiente trabajo al modelo frontera sin esconder fallos reales?** 

## 3. Contrato

### 3.1 Entrada y salida

```ts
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

export interface TriageRequest {s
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
```

### 3.2 Reglas del contrato

1. Cada línea de `evidence` existe literalmente en el log, con su número de línea. Un test lo comprueba.
2. Si el triage falla o tarda demasiado, el cliente devuelve `escalate`. El triage nunca bloquea al sistema que lo llama.
3. El componente nunca decide `retry` dos veces seguidas para el mismo `headSha`.
4. La relación entre `cause` y `action` es tu decisión de diseño. Explícala en `DECISIONS.md`.

## 4. Restricciones


| Restricción              | Valor                                                                               |
| ------------------------ | ----------------------------------------------------------------------------------- |
| Hardware de inferencia   | Portátil Apple Silicon con 16 GB, o Linux x86 con 16 GB y sin GPU                   |
| Memoria del proceso      | 6 GB como máximo                                                                    |
| Latencia                 | p95 de 10 s o menos por log, en ese hardware                                        |
| Privacidad en inferencia | El log no sale de la máquina. No hay llamadas a APIs externas.                      |
| Licencia del modelo      | Compatible con uso comercial                                                        |
| Entrenamiento            | Puedes usar una GPU externa. Indica las horas de GPU que usaste.                    |
| Etiquetado               | Puedes usar un modelo frontera como profesor. Explica cómo verificas sus etiquetas. |


### 4.1 Recursos que te damos

- **Entrenamiento y etiquetado:** si necesitas una GPU, otra key o un servicio para entrenar o etiquetar, pídenoslo. Indica para qué lo necesitas.

## 5. Modelo de coste

Usa estos valores para calcular el coste esperado. Son supuestos de la prueba, no datos reales.


| Acción        | Coste base                        | Penalización si la acción es incorrecta               |
| ------------- | --------------------------------- | ----------------------------------------------------- |
| `retry`       | 0,15 € (una ejecución de CI)      | +3,00 € si el fallo es real (`test`, `type`, `build`) |
| `local-fix`   | 0,15 € (una ejecución de CI)      | +1,00 € si la corrección no resuelve el fallo         |
| `escalate`    | 1,20 € (una ejecución del agente) | —                                                     |
| `needs-human` | 4,00 € (tiempo de una persona)    | —                                                     |


**Restricción dura:** como máximo el 3 % de los fallos reales (`test`, `type`, `build`) termina en `retry`.

El componente tiene que optimizar el coste esperado por cada 100 fallos de CI y cumplir la restricción dura.

## 6. Datos

No te damos datos. Construye tu propio dataset con logs públicos de GitHub Actions.

Requisitos mínimos:

- 300 logs de fallos o más.
- 5 repositorios open source o más.
- 2 ecosistemas o más. Uno de ellos es TypeScript.
- 100 logs o más con la etiqueta verificada por ti, a mano.

Documenta el dataset en `data/DATASHEET.md`: origen, criterio de etiquetado, distribución de clases y limitaciones conocidas.

## 7. Qué tienes que entregar

Entrega un repositorio git con el historial completo. No hagas squash.

1. **Servicio `ci-triage`** con dos formas de uso:
   - CLI: `ci-triage < log.txt` con salida JSON.
   - HTTP: `POST /v1/triage`, con el contrato de la sección 3.
2. **Evaluación reproducible:** el comando `make eval` genera una tabla con estas configuraciones:
   - Reglas sin modelo (por ejemplo, expresiones regulares).
   - Modelo local solo con prompting.
   - Modelo local con tu ajuste.
   - Un modelo frontera como referencia. Ejecútalo sobre una muestra si el coste es alto.
3. **Métricas de la tabla**, para cada configuración.
4. **`DECISIONS.md`** con las decisiones, las alternativas que descartaste y una recomendación final: ¿pondrías esto en producción? ¿En qué condiciones?
5. **Log de tus sesiones con la IA.** Exporta las conversaciones o los logs de tu herramienta. No los evaluamos por la cantidad de IA que usas. Los usamos para entender cómo trabajas.
6. **README** con la forma de ejecutar el servicio en tres comandos o menos.

## 8. Qué valoramos

- El criterio para construir y etiquetar los datos.
- El rigor de la evaluación.
- La calidad del servicio y del cliente TypeScript: contrato, tests, errores y facilidad para cambiar el modelo.
- La claridad de las decisiones y la honestidad de las conclusiones.

No esperamos que completes todo. Si no tienes tiempo para una parte, prioriza y explica por qué en `DECISIONS.md`.

## 9. Defensa

Después de la entrega, hacemos una sesión de 60 a 75 minutos:

1. Presentas tu solución y tus resultados en 15 minutos.
2. Te damos un requisito nuevo. Lo trabajas delante de nosotros, con tus herramientas de IA.
3. Hablamos de tus decisiones.

Trae tu portátil con el entorno preparado. El servicio y `make eval` tienen que funcionar en tu máquina.

## 10. Preguntas

Si algo no está claro, pregúntanos por correo. Si prefieres no preguntar, toma una decisión y escríbela en `DECISIONS.md`.