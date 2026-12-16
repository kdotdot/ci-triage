# Implementación de un sistema declarativo de configuración de pipelines para ci-triage

## 1. Contexto del proyecto

`ci-triage` es un sistema local de diagnóstico y clasificación de fallos de integración continua.

Su arquitectura se basa en la composición de tres componentes intercambiables:

```text
TriageRequest
    │
    ▼
Compressor
    │
    ▼
Diagnoser
    │
    ▼
DecisionPolicy
    │
    ▼
TriageResult
```

La clase `TriagePipeline` recibe estos componentes mediante inyección de dependencias. También recibe un tokenizador, un presupuesto de tokens y los metadatos identificativos del modelo.

Actualmente, los pipelines se construyen manualmente en el código principal o mediante configuraciones específicas del sistema de evaluación.

Esto genera duplicación de responsabilidades entre evaluación, CLI y API HTTP, y dificulta garantizar que los pipelines evaluados sean exactamente los mismos que se utilizan posteriormente en producción.

## 2. Objetivo general

Implementar un sistema centralizado, declarativo, validado y reproducible de configuración y construcción de pipelines.

Cada pipeline deberá poder definirse mediante un archivo TOML independiente y cargarse mediante una interfaz común:

```python
from ci_triage.configuration import load_pipeline

pipeline = load_pipeline("qwen3-tuned")
result = pipeline.run(request)
```

Esta interfaz deberá poder utilizarse desde:

- CLI.
- API HTTP.
- Sistema de evaluación.
- Scripts independientes.
- Tests.
- Futuras integraciones.

La construcción de pipelines deberá ser responsabilidad del núcleo de `ci_triage`, no del sistema de evaluación.

## 3. Principios de diseño

Respetar los siguientes principios:

- Simplicidad.
- Separación de responsabilidades.
- Inyección de dependencias.
- Composición frente a herencia.
- Validación temprana.
- Reproducibilidad experimental.
- Compatibilidad con los componentes existentes.
- Ausencia de dependencias innecesarias.
- Independencia respecto al directorio de trabajo.
- Configuración explícita, sin mecanismos implícitos difíciles de rastrear.

Utilizar `tomllib`, Pydantic y la biblioteca estándar de Python siempre que sea posible.

No introducir Hydra, OmegaConf, frameworks de inyección de dependencias, sistemas de descubrimiento automático de plugins ni mecanismos de herencia entre configuraciones.

No modificar el comportamiento diagnóstico, las reglas de compresión, los prompts ni las políticas de decisión como parte de esta refactorización.

---

## FASE 0. Inspección del repositorio

Antes de modificar el código, inspeccionar:

```text
src/ci_triage/pipeline.py
src/ci_triage/protocols.py
src/ci_triage/contracts.py
src/ci_triage/models.py
src/ci_triage/paths.py
src/ci_triage/loader.py
src/ci_triage/tokenizer.py
src/ci_triage/cli.py
src/ci_triage/api.py
src/ci_triage/configs/assets.toml

src/ci_triage/compression/
src/ci_triage/diagnosis/
src/ci_triage/decision/

evaluation/
training/export_gguf.py
pyproject.toml
Makefile
tests/
```

Identificar:

1. Las firmas reales de los constructores de todos los componentes.
2. Los protocolos implementados por cada componente.
3. El mecanismo actual de resolución de rutas y recursos.
4. El mecanismo actual de construcción de pipelines en evaluación.
5. Los puntos de entrada registrados en `pyproject.toml`.
6. El ciclo de vida del pipeline en la API HTTP.
7. Las dependencias opcionales de inferencia.
8. La gestión actual de los presupuestos de tokens.
9. El mecanismo utilizado para generar configuraciones de evaluación después del entrenamiento.
10. Los tests existentes que podrían verse afectados.

Reutilizar las implementaciones existentes siempre que sea posible.

Las firmas y ejemplos de este documento expresan la arquitectura deseada. Si existe alguna discrepancia con el repositorio, adaptar la implementación a los contratos reales y documentar la decisión.

No introducir cambios ajenos al objetivo de esta tarea.

---

## FASE 1. Estructura de directorios

Mantener la estructura actual del proyecto y añadir un subpaquete `configuration`.

La estructura objetivo es:

```text
src/
└── ci_triage/
    ├── __init__.py
    ├── api.py
    ├── cli.py
    ├── compression/
    │   ├── compressors/
    │   │   ├── __init__.py
    │   │   ├── base_compressor.py
    │   │   ├── identity_compressor.py
    │   │   └── positive_rule_compressor.py
    │   ├── __init__.py
    │   ├── matcher.py
    │   └── patterns.py
    ├── configs/
    │   ├── assets.toml
    │   └── pipelines/
    │       ├── identity-rules.toml
    │       ├── head-tail-rules.toml
    │       ├── positive-rules.toml
    │       ├── qwen3-base.toml
    │       └── qwen3-tuned.toml
    ├── configuration/
    │   ├── __init__.py
    │   ├── schemas.py
    │   ├── loader.py
    │   ├── registry.py
    │   └── factory.py
    ├── contracts.py
    ├── decision/
    │   └── rule_based_policy.py
    ├── diagnosis/
    │   ├── llama_cpp_diagnoser.py
    │   ├── qwen_prompt.py
    │   └── rule_based_diagnoser.py
    ├── loader.py
    ├── models.py
    ├── normalization.py
    ├── paths.py
    ├── pipeline.py
    ├── protocols.py
    └── tokenizer.py
```

Responsabilidades:

| Archivo | Responsabilidad |
|---|---|
| `configuration/schemas.py` | Esquemas Pydantic |
| `configuration/loader.py` | Localización, lectura y validación de TOML |
| `configuration/registry.py` | Registro de componentes disponibles |
| `configuration/factory.py` | Resolución de recursos, instanciación y composición |
| `configuration/__init__.py` | Interfaz pública |
| `configs/pipelines/` | Configuraciones declarativas de pipelines |
| `configs/assets.toml` | Manifiesto de recursos congelados |

Mantener `ci_triage/loader.py` como módulo de carga del dataset. No confundirlo con `ci_triage/configuration/loader.py`.

---

## FASE 2. Definición del esquema de configuración

Implementar los modelos Pydantic necesarios en:

```text
src/ci_triage/configuration/schemas.py
```

### 2.1. ComponentConfig

Representará la configuración de un componente individual.

```python
class ComponentConfig(BaseModel):
    type: str
    kwargs: dict[str, Any] = Field(default_factory=dict)
```

Ejemplo TOML:

```toml
[diagnoser]
type = "rules"

[diagnoser.kwargs]
min_strength = 0.6
min_margin = 0.15
```

Requisitos:

- Rechazar campos desconocidos.
- Rechazar identificadores vacíos.
- Permitir componentes sin argumentos adicionales.
- Evitar valores mutables compartidos entre instancias.
- No instanciar componentes durante la validación del esquema.

### 2.2. PipelineConfig

Representará la configuración completa de un pipeline.

Esquema orientativo:

```python
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ci_triage.contracts import ModelInfo


class ComponentConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str = Field(min_length=1)
    kwargs: dict[str, Any] = Field(default_factory=dict)


class PipelineConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    schema_version: Literal[1] = 1

    compression_max_tokens: int = Field(gt=0)

    model: ModelInfo
    tokenizer: ComponentConfig
    compressor: ComponentConfig
    diagnoser: ComponentConfig
    policy: ComponentConfig
```

Reutilizar `ModelInfo` en lugar de crear una representación equivalente.

La configuración deberá incluir todos los componentes necesarios para construir un `TriagePipeline`.

No introducir campos específicos de evaluación, como:

- Dataset.
- Split.
- Métricas.
- Semilla experimental.
- Escenarios hipotéticos de éxito de reparación.
- Directorios de resultados.

Estos pertenecen a la configuración del experimento, no a la definición del pipeline.

### 2.3. Validaciones

Validar como mínimo:

- Versión del esquema soportada.
- Presupuesto de compresión positivo.
- Presencia de los componentes obligatorios.
- Identificadores de componentes válidos.
- Campos desconocidos.
- Argumentos incompatibles con los constructores.
- Referencias a recursos incorrectas o contradictorias.
- Parámetros de inferencia incompatibles.

Separar la validación estructural de la configuración de la comprobación de recursos disponibles en el ordenador.

Debe ser posible leer y validar estructuralmente una configuración sin haber descargado los modelos.

---

## FASE 3. Registro de componentes

Implementar un registro explícito en:

```text
src/ci_triage/configuration/registry.py
```

El registro relacionará identificadores estables con las implementaciones existentes.

### Tokenizers

| Identificador | Implementación |
|---|---|
| `llama-cpp` | `LlamaCppTokenizer` |
| `huggingface` | `HuggingFaceTokenizer`, si continúa disponible |

### Compressors

| Identificador | Implementación |
|---|---|
| `identity` | `IdentityCompressor` |
| `head-tail` | `BaseCompressor` |
| `positive-rules` | `PositiveRuleCompressor` |

### Diagnosers

| Identificador | Implementación |
|---|---|
| `rules` | `RuleBasedDiagnoser` |
| `llama-cpp` | `LlamaCppDiagnoser` |

### Decision policies

| Identificador | Implementación |
|---|---|
| `rules` | `RuleBasedDecisionPolicy` |

Inspeccionar si existen otros componentes reales que deban incorporarse.

### 3.1. Motivación

Las configuraciones de producción no deberán depender de referencias dinámicas arbitrarias como:

```toml
factory = "ci_triage.diagnosis.rule_based_diagnoser:RuleBasedDiagnoser"
```

En su lugar:

```toml
[diagnoser]
type = "rules"
```

Esto desacopla los TOML de la organización interna del código Python.

### 3.2. Restricciones

- Utilizar registros separados para cada categoría de componente.
- Rechazar identificadores desconocidos.
- Proporcionar errores que indiquen los identificadores válidos.
- No permitir que un TOML importe o ejecute código Python arbitrario.
- No utilizar `eval()` ni `exec()`.
- No utilizar un registro global modificable mediante efectos secundarios de importación.

### 3.3. Lazy imports

Evitar cargar dependencias pesadas cuando no sean necesarias.

El hecho de importar `ci_triage.configuration` no deberá cargar pesos ni exigir automáticamente todas las dependencias opcionales de inferencia.

Se pueden utilizar referencias internas fijas a módulos y clases, resueltas mediante `importlib` cuando se solicite un componente.

Estas referencias deberán estar controladas por el registro del código fuente, nunca por cadenas arbitrarias proporcionadas desde un TOML externo.

Los componentes exclusivamente experimentales, como `CharacterTokenizer` y `EscalatePolicy`, deberán permanecer en `evaluation` salvo que exista una necesidad real de utilizarlos en producción.

---

## FASE 4. Carga de configuraciones

Implementar:

```text
src/ci_triage/configuration/loader.py
```

Interfaz pública:

```python
def load_pipeline_config(
    name_or_path: str | Path,
) -> PipelineConfig:
    ...
```

### 4.1. Configuraciones incorporadas al paquete

Permitir:

```python
config = load_pipeline_config("qwen3-tuned")
```

Resolver el identificador contra:

```text
ci_triage/configs/pipelines/qwen3-tuned.toml
```

Utilizar `importlib.resources` para acceder a las configuraciones incluidas en el paquete.

No depender de:

```python
Path.cwd()
```

Ni de rutas relativas a la raíz del repositorio para localizar configuraciones incorporadas.

El mecanismo deberá funcionar también cuando el proyecto se instale como paquete Python.

### 4.2. Configuraciones externas

Permitir:

```python
config = load_pipeline_config(
    Path("/tmp/custom-pipeline.toml")
)
```

Y:

```python
config = load_pipeline_config(
    "./custom-pipeline.toml"
)
```

Establecer una regla explícita para distinguir nombres de configuraciones incorporadas y rutas a archivos externos.

Un objeto `Path` representa siempre una ruta. Una cadena con separadores de ruta o extensión `.toml` representa una ruta explícita. Los demás identificadores representan configuraciones incorporadas.

No sustituir silenciosamente una ruta inexistente por una configuración incorporada.

### 4.3. Lectura y validación

Utilizar:

```python
tomllib.load(...)
```

Y posteriormente:

```python
PipelineConfig.model_validate(...)
```

Los errores deberán aportar contexto suficiente para identificar:

- El archivo o configuración solicitada.
- El campo incorrecto.
- El componente afectado.
- La causa del error.

No ocultar excepciones relevantes mediante bloques `except Exception` genéricos.

### 4.4. Descubrimiento

Implementar una función sencilla:

```python
def list_pipeline_configs() -> list[str]:
    ...
```

Deberá devolver los nombres de las configuraciones incorporadas, ordenados alfabéticamente.

No construir los pipelines ni cargar sus modelos para enumerarlos.

---

## FASE 5. Integración con los recursos congelados

El proyecto ya dispone de:

```text
src/ci_triage/configs/assets.toml
```

Este manifiesto contiene las referencias al dataset y los modelos congelados publicados en GitHub Releases.

Estructura relevante:

```toml
[models.base]
repository = "kdotdot/ci-triage"
revision = "models-v1.0.0"
filename = "base-Q4_K_M.gguf"
url = "..."
sha256 = "..."

[models.tuned]
repository = "kdotdot/ci-triage"
revision = "models-v1.0.0"
filename = "tuned-Q4_K_M.gguf"
url = "..."
sha256 = "..."
```

No modificar los hashes, URLs o versiones existentes.

De momento los archivos no estan subidos a Github Release. Se hara en el futuro. Falta por implementar la descarga y verificacion de los modelos, que se hara de forma similar al dataset (scripts/download_models.py). Asume que los modelos ya estan descargados y validados en $MODELS_DIR/models-v1.0.0/base-Q4_K_M.gguf y $MODELS_DIR/models-v1.0.0/tuned-Q4_K_M.gguf

### 5.1. Referencias simbólicas

Los pipelines deberán poder referenciar los recursos mediante identificadores:

```toml
[tokenizer]
type = "llama-cpp"

[tokenizer.kwargs]
asset = "models.base"
```

```toml
[diagnoser]
type = "llama-cpp"

[diagnoser.kwargs]
asset = "models.tuned"
```

La factoría deberá resolver estas referencias y proporcionar al constructor el argumento que corresponda, previsiblemente `model_name`.

El parámetro `asset` pertenece al sistema de configuración. No debe pasarse directamente a constructores que no lo admitan.

### 5.2. Resolución de recursos

Inspeccionar primero `paths.py`, los scripts de descarga y cualquier implementación existente de acceso a `assets.toml`.

Reutilizar la lógica existente.

La resolución deberá respetar la estructura actual de almacenamiento, previsiblemente:

```text
${MODELS_DIR}/
└── models-v1.0.0/
    ├── base-Q4_K_M.gguf
    └── tuned-Q4_K_M.gguf
```


### 5.3. Modelos experimentales

También deberá ser posible utilizar un modelo local que todavía no haya sido publicado como recurso congelado:

```toml
[diagnoser]
type = "llama-cpp"

[diagnoser.kwargs]
model_name = "/path/to/experimental-model.gguf"
n_ctx = 4096
max_tokens = 192
```

Esto es necesario para evaluar modelos recién entrenados antes de publicarlos.

`asset` y `model_name` deberán ser mutuamente excluyentes cuando representen el mismo recurso.

Documentar cómo se interpretan las rutas relativas de modelos, respetando el contrato actual de `MODELS_DIR`.

### 5.4. Restricciones

- No descargar modelos automáticamente al cargar un pipeline.
- No modificar el manifiesto desde la factoría.
- No introducir rutas absolutas dependientes del ordenador en configuraciones incorporadas.
- Detectar recursos inexistentes antes de cargar pesos.
- Proporcionar instrucciones claras para obtener los recursos faltantes.
- Mantener la comprobación SHA-256 en el mecanismo de adquisición y verificación de assets.
- No recalcular innecesariamente el hash completo de los modelos en cada petición HTTP.

---

## FASE 6. Pipeline Factory

Implementar:

```text
src/ci_triage/configuration/factory.py
```

Interfaz:

```python
def build_pipeline(
    config: PipelineConfig,
) -> TriagePipeline:
    ...
```

La factoría será responsable de:

1. Resolver los identificadores de los componentes.
2. Resolver las referencias a recursos.
3. Validar los argumentos de construcción.
4. Comprobar la disponibilidad de los recursos locales.
5. Instanciar el tokenizador.
6. Instanciar el compressor.
7. Instanciar el diagnoser.
8. Instanciar la decision policy.
9. Construir el `TriagePipeline`.
10. Devolver el pipeline listo para utilizar.

Validar todos los componentes y recursos posibles antes de comenzar a cargar modelos pesados.

La construcción deberá ser conceptualmente equivalente a:

```python
return TriagePipeline(
    tokenizer=tokenizer,
    max_tokens=config.compression_max_tokens,
    compressor=compressor,
    classifier=diagnoser,
    policy=policy,
    model_info=config.model,
)
```

Inspeccionar la firma real de `TriagePipeline` antes de implementar.

### 6.1. Independencia del pipeline

`TriagePipeline` deberá continuar siendo independiente de:

- TOML.
- Registro de componentes.
- Sistema de archivos.
- Manifiesto de recursos.
- CLI.
- API HTTP.
- Sistema de evaluación.

La factoría construye objetos. El pipeline ejecuta el proceso diagnóstico.

No trasladar la lógica de inferencia ni la política de seguridad a la factoría.

### 6.2. Presupuestos de tokens

Distinguir explícitamente:

| Parámetro | Significado |
|---|---|
| `compression_max_tokens` | Presupuesto solicitado para comprimir el log |
| `n_ctx` | Capacidad del contexto del modelo |
| `max_tokens` del diagnoser | Presupuesto máximo de generación |

Ejemplo:

```toml
compression_max_tokens = 4096

[diagnoser.kwargs]
n_ctx = 4096
max_tokens = 192
```

Estos valores no significan que se puedan introducir 4096 tokens de log en un contexto de 4096 tokens.

Debe reservarse espacio para:

- System prompt.
- Plantilla de conversación.
- Delimitadores.
- Generación de la respuesta.

Inspeccionar y reutilizar el mecanismo existente de `compression_settings()` y los helpers de `qwen_prompt.py`.

No duplicar las fórmulas de cálculo del presupuesto.

No modificar la semántica utilizada durante el SFT.

Validar que la configuración permite obtener un presupuesto efectivo positivo y compatible con el contexto del modelo.

### 6.3. Seguridad

Preservar todas las restricciones existentes de la política de decisión, especialmente:

- No realizar dos `retry` consecutivos sobre el mismo SHA.
- Mantener el comportamiento fail-open hacia `escalate`.
- Preservar los umbrales de confianza existentes.
- No permitir que el sistema de configuración eluda las restricciones de seguridad.

No confundir un error de configuración al inicializar el servicio con un fallo diagnóstico durante la ejecución de una petición.

Un pipeline mal configurado deberá producir un error explícito de inicialización.

---

## FASE 7. Configuraciones incorporadas

Crear cinco configuraciones TOML en:

```text
src/ci_triage/configs/pipelines/
```

### 7.1. identity-rules.toml

```toml
name = "identity-rules"
schema_version = 1
compression_max_tokens = 4096

[model]
name = "rule-based"
version = "1.0.0"

[tokenizer]
type = "llama-cpp"

[tokenizer.kwargs]
asset = "models.base"

[compressor]
type = "identity"

[diagnoser]
type = "rules"

[diagnoser.kwargs]
min_strength = 0.6
min_margin = 0.15

[policy]
type = "rules"

[policy.kwargs]
min_confidence = 0.8
retry_confidence = 0.95
```

Preservar el comportamiento real de `IdentityCompressor`, incluyendo cualquier particularidad respecto al presupuesto de tokens.

### 7.2. head-tail-rules.toml

Misma configuración que `identity-rules.toml`, excepto:

```toml
name = "head-tail-rules"

[compressor]
type = "head-tail"
```

### 7.3. positive-rules.toml

Misma configuración que `identity-rules.toml`, excepto:

```toml
name = "positive-rules"

[compressor]
type = "positive-rules"
```

### 7.4. qwen3-base.toml

```toml
name = "qwen3-base"
schema_version = 1
compression_max_tokens = 4096

[model]
name = "qwen3-1.7b-base"
version = "1.0.0"

[tokenizer]
type = "llama-cpp"

[tokenizer.kwargs]
asset = "models.base"

[compressor]
type = "positive-rules"

[diagnoser]
type = "llama-cpp"

[diagnoser.kwargs]
asset = "models.base"
n_ctx = 4096
max_tokens = 192
n_threads = 8
n_gpu_layers = 0

[policy]
type = "rules"

[policy.kwargs]
min_confidence = 0.8
retry_confidence = 0.95
```

### 7.5. qwen3-tuned.toml

Misma configuración que `qwen3-base.toml`, excepto:

```toml
name = "qwen3-tuned"

[model]
name = "qwen3-1.7b-tuned"
version = "1.0.0"

[diagnoser.kwargs]
asset = "models.tuned"
n_ctx = 4096
max_tokens = 192
n_threads = 8
n_gpu_layers = 0
```

### 7.6. Equivalencia experimental

Los pipelines `qwen3-base` y `qwen3-tuned` deberán compartir:

- Tokenizador.
- Compressor.
- Configuración del compressor.
- Presupuesto de tokens.
- Tamaño del contexto.
- Presupuesto de generación.
- Número de threads.
- Configuración de inferencia CPU.
- Policy.
- Umbrales de confianza.
- Prompt.
- Parámetros de generación restantes.

Las únicas diferencias intencionadas deberán ser:

- Identificador del pipeline.
- Identificación del modelo.
- Recurso que contiene los pesos del modelo.

Conservar la equivalencia entre los modelos base y tuned normalizados y cuantizados mediante el mismo procedimiento.

No ajustar los parámetros utilizando el conjunto EVAL.

Los valores anteriores proceden de las configuraciones experimentales existentes y de la propuesta arquitectónica. Comprobar que coinciden con el comportamiento que se pretende preservar. Documentar cualquier diferencia necesaria, especialmente en los umbrales de decisión.

---

## FASE 8. Interfaz pública

Implementar en:

```text
src/ci_triage/configuration/__init__.py
```

Exportar:

```python
from ci_triage.configuration.schemas import (
    ComponentConfig,
    PipelineConfig,
)

from ci_triage.configuration.loader import (
    load_pipeline_config,
    list_pipeline_configs,
)

from ci_triage.configuration.factory import (
    build_pipeline,
)
```

Y proporcionar:

```python
def load_pipeline(
    name_or_path: str | Path,
) -> TriagePipeline:
    config = load_pipeline_config(name_or_path)
    return build_pipeline(config)
```

Definir `__all__` si es consistente con las convenciones del proyecto.

Los consumidores no deberían necesitar acceder a los detalles internos del registro.

API pública esperada:

```python
from ci_triage.configuration import (
    ComponentConfig,
    PipelineConfig,
    load_pipeline_config,
    list_pipeline_configs,
    build_pipeline,
    load_pipeline,
)
```

Ejemplos:

```python
pipeline = load_pipeline("qwen3-tuned")
```

```python
pipeline = load_pipeline("./experimental.toml")
```

```python
config = load_pipeline_config("qwen3-base")
pipeline = build_pipeline(config)
```

Mantener la separación entre cargar una configuración y construir un pipeline.

---

## FASE 9. Integración con CLI

Modificar:

```text
src/ci_triage/cli.py
```

Eliminar la construcción manual de los componentes cuando corresponda.

Añadir soporte para seleccionar el pipeline:

```bash
ci-triage request.json --pipeline qwen3-tuned
```

```bash
ci-triage request.json --pipeline positive-rules
```

```bash
ci-triage request.json --pipeline ./custom.toml
```

Estos comandos son orientativos. Adaptarlos a los puntos de entrada y argumentos reales registrados en `pyproject.toml`.

Añadir, si encaja con la CLI actual:

```bash
ci-triage --list-pipelines
```

La implementación deberá utilizar:

```python
pipeline = load_pipeline(args.pipeline)
```

Preservar:

- Contratos de entrada y salida.
- Compatibilidad con el cliente TypeScript.
- Validación de `TriageRequest`.
- Serialización de `TriageResult`.
- Códigos de salida existentes.
- Separación entre resultados JSON y mensajes de diagnóstico.

Los mensajes informativos y errores no deberán contaminar `stdout` cuando este se utilice para devolver JSON.

Conservar el pipeline predeterminado actual si existe. No cambiar silenciosamente los valores predeterminados ni la interfaz pública de la CLI.

---

## FASE 10. Integración con la API HTTP

Modificar:

```text
src/ci_triage/api.py
```

La API deberá utilizar el mismo sistema de construcción.

El pipeline se seleccionará durante la inicialización del servicio.

Permitir una variable de entorno:

```bash
CI_TRIAGE_PIPELINE=qwen3-tuned
```

Si la API ya dispone de un mecanismo equivalente de configuración, reutilizarlo.

### 10.1. Ciclo de vida

El pipeline deberá construirse una sola vez por instancia del servidor o worker.

Flujo esperado:

```text
Server startup
    │
    ▼
Load pipeline configuration
    │
    ▼
Validate configuration
    │
    ▼
Load model and build pipeline
    │
    ▼
Accept HTTP requests
```

Durante cada petición, reutilizar el pipeline existente.

No cargar el modelo nuevamente por petición.

Si se utiliza FastAPI, integrar la inicialización mediante el mecanismo de ciclo de vida existente, preferiblemente `lifespan` si resulta compatible con la implementación actual.

### 10.2. Concurrencia

Inspeccionar la seguridad de uso concurrente de `LlamaCppDiagnoser`.

No asumir que una misma instancia del backend puede utilizarse simultáneamente desde varios threads.

Preservar los mecanismos de exclusión mutua existentes o introducir una solución mínima si resulta necesaria para reutilizar correctamente el modelo.

Evitar configurar múltiples workers por defecto si esto provoca cargar varias copias del modelo en memoria.

### 10.3. Restricciones

- No permitir que los clientes HTTP envíen nombres de clases o configuraciones arbitrarias.
- No modificar el contrato HTTP existente.
- No modificar las rutas de los endpoints sin necesidad.
- No introducir endpoints de administración.
- No introducir recarga dinámica de modelos.
- Mantener el comportamiento fail-open durante la ejecución de peticiones.

Una configuración inválida deberá impedir que el servidor comience a aceptar peticiones con un pipeline incorrectamente inicializado.

---

## FASE 11. Integración con el sistema de evaluación

Esta fase requiere especial cuidado.

Actualmente, el sistema de evaluación permite definir catálogos de tokenizadores, compressors, diagnosers, policies y pipelines en un mismo TOML.

El nuevo sistema debe permitir reutilizar las configuraciones de producción sin perder las capacidades de evaluación experimental existentes.

### 11.1. Evaluación end-to-end

Permitir configuraciones de experimentos como:

```toml
seed = 42
split = "eval"

pipelines = [
    "positive-rules",
    "qwen3-base",
    "qwen3-tuned",
]
```

Cada elemento representa una configuración incorporada o una ruta explícita a un TOML de pipeline.

El evaluador deberá utilizar la interfaz común:

```python
for pipeline_name in experiment.pipelines:
    config = load_pipeline_config(pipeline_name)
    pipeline = build_pipeline(config)

    # Existing evaluation logic
```

El formato exacto deberá integrarse con el esquema actual del evaluador.

### 11.2. Evaluaciones aisladas

Preservar la posibilidad de evaluar independientemente:

- Compressors.
- Diagnosers.
- Decision policies.
- Pipelines completos.

No obligar a construir un `TriagePipeline` completo para evaluar únicamente un compressor.

No eliminar la funcionalidad de composición experimental que permita comparar componentes individualmente.

Cuando resulte útil, reutilizar los mecanismos de resolución e instanciación del nuevo registro.

### 11.3. Smoke tests

Preservar los experimentos que utilizan:

```python
CharacterTokenizer
EscalatePolicy
```

Estos componentes tienen finalidades experimentales y no deberán trasladarse automáticamente al código principal.

Los smoke tests deberán poder ejecutarse sin descargar los modelos de producción.

Mantener la distinción entre conteos de bytes y tokens reales.

### 11.4. Reproducibilidad

Registrar en los resultados experimentales:

- Nombre del pipeline.
- Configuración efectiva.
- Identificación y versión del modelo.
- Referencia al recurso utilizado.
- SHA-256 declarado del recurso congelado, cuando exista.
- Parámetros de inferencia.
- Configuración del compressor.
- Configuración de la policy.

Conservar los metadatos experimentales existentes.

La evaluación deberá utilizar los mismos pipelines que CLI y API cuando se soliciten configuraciones de producción.

### 11.5. Gestión de memoria

Evitar cargar simultáneamente todos los modelos GGUF si no es necesario.

Siempre que sea compatible con el evaluador existente, construir, evaluar y liberar los pipelines secuencialmente.

### 11.6. Migración

Migrar de forma explícita los experimentos afectados.

No eliminar indiscriminadamente el formato de evaluación anterior.

Si sigue siendo necesario para evaluar componentes aislados, mantenerlo limitado al contexto experimental.

No conservar dos mecanismos independientes para construir un mismo pipeline de producción.

---

## FASE 12. Adaptación del exportador GGUF

Inspeccionar:

```text
training/export_gguf.py
```

Actualmente, el exportador genera un `comparison.toml` que contiene definiciones de componentes y pipelines.

Adaptar esta funcionalidad al nuevo sistema.

Para modelos recién exportados que todavía no estén registrados en `assets.toml`, generar configuraciones externas de pipeline:

```text
artifacts/sft/gguf/
├── base-Q4_K_M.gguf
├── tuned-Q4_K_M.gguf
├── base-pipeline.toml
├── tuned-pipeline.toml
└── comparison.toml
```

Las configuraciones `base-pipeline.toml` y `tuned-pipeline.toml` deberán referenciar los GGUF realmente generados por esa ejecución.

No utilizar `models.base` o `models.tuned` si esas referencias apuntan a otros modelos congelados.

El archivo `comparison.toml` deberá referenciar las dos configuraciones externas.

Preservar:

- La interfaz actual del exportador.
- La normalización equivalente de los modelos.
- La fusión del adaptador LoRA.
- Las verificaciones de equivalencia de tensores.
- La cuantización.
- El tokenizador compartido.
- Los presupuestos de tokens.
- Las opciones de conservación de archivos intermedios.

No repetir el entrenamiento ni regenerar modelos existentes como parte de esta tarea.

No modificar los hiperparámetros del SFT.

---

## FASE 13. Empaquetado

Inspeccionar el sistema de construcción definido en:

```text
pyproject.toml
```

Asegurar que los archivos siguientes se incluyen en la distribución del paquete:

```text
ci_triage/configs/assets.toml
ci_triage/configs/pipelines/*.toml
```

Adaptar la configuración al backend de empaquetado existente.

No cambiar el backend de construcción sin una razón técnica justificada.

Verificar que las configuraciones pueden cargarse después de instalar el paquete, independientemente de la ubicación del directorio de trabajo.

---

## FASE 14. Tests

Añadir:

```text
tests/
└── configuration/
    ├── test_schemas.py
    ├── test_loader.py
    ├── test_registry.py
    └── test_factory.py
```

Adaptar esta estructura si el proyecto sigue convenciones diferentes.

### 14.1. Tests de esquemas

Comprobar:

- Configuración válida.
- Campos obligatorios ausentes.
- Campos desconocidos.
- Versión de esquema no soportada.
- Presupuestos negativos o nulos.
- Identificadores vacíos.
- Independencia de los diccionarios `kwargs`.

### 14.2. Tests del loader

Comprobar:

- Carga por nombre.
- Carga por ruta.
- Carga de configuraciones incorporadas.
- Independencia del directorio de trabajo.
- TOML inexistente.
- TOML inválido.
- Configuración estructuralmente inválida.
- Enumeración de configuraciones disponibles.

Verificar que pueden cargarse todos los TOML incorporados sin descargar modelos.

### 14.3. Tests del registro

Comprobar:

- Resolución de identificadores válidos.
- Rechazo de identificadores desconocidos.
- Separación entre categorías.
- Ausencia de importaciones pesadas innecesarias.
- Rechazo de referencias arbitrarias a código Python.

### 14.4. Tests de la factoría

Comprobar:

- Construcción correcta de componentes.
- Propagación de argumentos.
- Resolución de referencias a assets.
- Resolución de modelos experimentales locales.
- Rechazo de referencias contradictorias.
- Detección de modelos inexistentes.
- Rechazo de argumentos incompatibles.
- Construcción correcta de `TriagePipeline`.
- Preservación de los metadatos del modelo.
- Validación de presupuestos de inferencia.
- Ausencia de mutaciones sobre la configuración original.

Utilizar mocks o componentes simulados para evitar cargar modelos reales.

### 14.5. Tests de equivalencia experimental

Comprobar automáticamente que `qwen3-base.toml` y `qwen3-tuned.toml` solo difieren en los campos autorizados.

Comprobar también que los tres pipelines de reglas difieren únicamente en su identificación y compressor.

### 14.6. Tests de integración

Comprobar:

- Selección de pipeline desde CLI.
- Selección de pipeline desde API.
- Construcción única del pipeline durante la inicialización del servidor.
- Compatibilidad con el evaluador.
- Preservación de los smoke tests.
- Preservación del contrato JSON.
- Preservación de las restricciones de seguridad.

Los tests unitarios y smoke tests no deberán requerir:

- GPU.
- Acceso a Internet.
- Descarga de modelos.
- Acceso al dataset completo.
- Ejecución del entrenamiento.

Los tests que requieran recursos reales deberán identificarse explícitamente como tests de integración.

---

## FASE 15. Documentación

Actualizar el README y la documentación existente.

Documentar:

1. Cómo enumerar pipelines disponibles.
2. Cómo seleccionar un pipeline desde CLI.
3. Cómo configurar el servidor HTTP.
4. Cómo crear un pipeline personalizado.
5. Cómo referenciar modelos congelados.
6. Cómo utilizar modelos locales experimentales.
7. Cómo evaluar pipelines existentes.
8. Cómo registrar un nuevo componente.
9. Cómo funcionan los presupuestos de tokens.
10. Cómo obtener los assets necesarios.

Incluir un ejemplo de TOML completo.

Incluir un ejemplo de uso programático:

```python
from ci_triage.configuration import load_pipeline

pipeline = load_pipeline("qwen3-tuned")
result = pipeline.run(request)
```

Explicar la separación conceptual:

```text
assets.toml
    → Qué recursos existen.

Pipeline TOML
    → Cómo se construye un pipeline.

Evaluation TOML
    → Qué experimentos se ejecutan.

Training configuration
    → Cómo se entrena un modelo.
```

Crea una copia de DECISIONS.md (DECISIONS_AI_GEN.md) en la que expliques todo de manera simple pero concreta. Utiliza DECISIONS.md como plantilla e intenta incluir la informacion que ya esta presente ahi pero actualizada.

---

## 16. Restricciones generales de implementación

No realizar las siguientes operaciones:

- Modificar las anotaciones del dataset.
- Modificar los splits TRAIN/EVAL.
- Ejecutar EVAL para seleccionar parámetros.
- Cambiar los pesos congelados.
- Modificar los hashes del manifiesto.
- Repetir el entrenamiento.
- Cambiar el prompt de Qwen.
- Modificar los algoritmos diagnósticos.
- Modificar las reglas de compresión.
- Cambiar los umbrales de seguridad sin justificación explícita.
- Introducir dependencias innecesarias.
- Reformatear archivos no relacionados.
- Realizar refactorizaciones generales ajenas al objetivo.
- Crear commits, publicar releases o subir archivos a servicios externos.

Mantener la compatibilidad con los requisitos originales de la prueba técnica, incluyendo inferencia local, restricciones de memoria, latencia y seguridad de las acciones.

No afirmar que se cumplen las restricciones de rendimiento sin haber realizado las mediciones correspondientes.

## 17. Criterios de aceptación

La implementación se considerará completa cuando:

- [ ] Cada pipeline de producción disponga de un TOML independiente.
- [ ] Todos los TOML incorporados puedan validarse sin cargar modelos.
- [ ] Exista un registro explícito de componentes.
- [ ] Exista una única factoría de pipelines de producción.
- [ ] `load_pipeline("qwen3-tuned")` construya el pipeline correspondiente.
- [ ] Puedan cargarse configuraciones externas.
- [ ] Los modelos congelados se resuelvan mediante `assets.toml`.
- [ ] Los modelos experimentales locales también estén soportados.
- [ ] CLI y API utilicen la misma factoría.
- [ ] La API reutilice el pipeline entre peticiones.
- [ ] Evaluación pueda utilizar las configuraciones de producción.
- [ ] Las evaluaciones aisladas de componentes continúen funcionando.
- [ ] Los smoke tests continúen funcionando sin modelos reales.
- [ ] El exportador genere configuraciones compatibles con el nuevo sistema.
- [ ] Los pipelines base y tuned mantengan equivalencia experimental.
- [ ] Los presupuestos de tokens sean correctos y consistentes con el SFT.
- [ ] Se preserven las restricciones de seguridad.
- [ ] Las configuraciones TOML se incluyan en el paquete distribuido.
- [ ] Los tests existentes continúen pasando.
- [ ] Los nuevos tests pasen correctamente.
- [ ] La documentación refleje la nueva arquitectura.

## 18. Entregable final

Implementar los cambios directamente en el repositorio.

Ejecutar los tests, linters y comprobaciones de tipos que ya utilice el proyecto.

No ejecutar operaciones costosas de entrenamiento o inferencia masiva.

Al finalizar, proporcionar un informe que incluya:

1. Resumen de la arquitectura implementada.
2. Archivos creados.
3. Archivos modificados.
4. Decisiones de diseño adoptadas.
5. Cambios de compatibilidad.
6. Comandos de uso.
7. Tests ejecutados y resultados reales.
8. Limitaciones pendientes.
9. Diferencias respecto a este plan y su justificación.

Priorizar una implementación funcional, mínima, mantenible y suficientemente rigurosa para una prueba de concepto.

Cada incremento de complejidad deberá estar justificado por una necesidad real del proyecto.
