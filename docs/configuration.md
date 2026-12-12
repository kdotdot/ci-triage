# Configuración de pipelines

La construcción pertenece a `ci_triage.configuration`. El pipeline sigue recibiendo
objetos por inyección de dependencias y no conoce TOML, rutas ni evaluación.

| Archivo | Responsabilidad |
|---|---|
| `configs/assets.toml` | Qué recursos congelados existen |
| `configs/pipelines/*.toml` | Cómo construir cada pipeline |
| `evaluation/configs/*.toml` | Qué experimentos ejecutar |
| Configuración de entrenamiento | Cómo ajustar y exportar el modelo |

## Uso desde Python, CLI y HTTP

```python
from ci_triage.configuration import (
    load_pipeline,
    load_pipeline_config,
    build_pipeline,
    list_pipeline_configs,
)

print(list_pipeline_configs())
config = load_pipeline_config("qwen3-tuned")  # Sin cargar modelos.
pipeline = build_pipeline(config)
result = pipeline.run(request)  # request es un TriageRequest.

# Equivalente:
pipeline = load_pipeline("qwen3-tuned")
result = pipeline.run(request)
```

```bash
uv run ci-triage --list-pipelines
uv run ci-triage request.json --pipeline positive-rules
uv run ci-triage --pipeline ./custom.toml < request.json
CI_TRIAGE_PIPELINE=qwen3-tuned uv run ci-triage-server
uv run ci-triage-server --pipeline ./custom.toml --host 127.0.0.1 --port 8000
```

El valor predeterminado es `positive-rules`. CLI y HTTP reciben el contrato JSON
completo, incluido `previousAttempts`. HTTP expone `POST /v1/triage`; no acepta
selección de pipeline en las peticiones. El servidor construye el pipeline antes
de escuchar, lo reutiliza y serializa las llamadas completas con un lock, incluida
la tokenización. Al cerrarse espera a las peticiones activas y libera los backends.
No se lanzan workers adicionales ni se recargan modelos.

CLI devuelve código 0 y JSON en una ejecución válida, incluso si un fallo de
ejecución obliga a devolver `unknown/escalate`. Entrada o inicialización inválida
produce código 2, sin JSON y con diagnóstico en stderr. HTTP devuelve 400 para
entrada inválida, 415 para contenido distinto de JSON, 404 para otra ruta y 200
para un resultado de triage, incluido el fallback de ejecución. La entrada HTTP
requiere `Content-Length`; no se admite transferencia chunked.

La biblioteca `pipeline.run()` conserva sus excepciones, de modo que evaluación
puede registrar fallos como errores y no como predicciones. Los adaptadores CLI y
HTTP son la frontera de fallback. El timeout de lectura HTTP es de 10 s; no es un
límite de inferencia. No hay cancelación forzosa del backend ni garantía medida de
p95 ≤ 10 s o RAM ≤ 6 GB. El consumidor necesita su propio timeout y fallback.
Este servidor de biblioteca estándar está destinado a la prueba de concepto local.

## Nombres y rutas

Un `Path` siempre representa un archivo. Una cadena con `/`, `\` o extensión
`.toml` representa una ruta explícita; las demás cadenas son nombres incorporados.
Una ruta inexistente nunca se sustituye por un nombre incorporado.

Los TOML incorporados se leen con `importlib.resources`, también desde un wheel
instalado y desde cualquier directorio de trabajo. `CONFIGS_DIR` no sustituye este
catálogo: para configuraciones propias se pasa una ruta explícita.
`CONFIGS_DIR` y `ASSETS_CONFIG` conservan su función existente para el manifiesto.

Rutas de recursos:

- `model_name` absoluto se utiliza directamente; `~` se expande.
- `model_name` relativo se resuelve desde `MODELS_DIR`, incluso en TOML externos.
- Una ruta de pipeline dentro de un experimento se resuelve desde el TOML del
  experimento. En llamadas directas de Python/CLI, se resuelve desde el directorio
  de trabajo del llamador.
- Las variables de rutas se leen al importar `ci_triage.paths`; configúralas antes
  de arrancar el proceso. Las configuraciones no interpolan variables de entorno.

## Ejemplo completo

```toml
name = "custom-qwen"
schema_version = 1
compression_max_tokens = 4096

[model]
name = "qwen3-experimental"
version = "experiment-1"

[tokenizer]
type = "llama-cpp"

[tokenizer.kwargs]
asset = "models.base"

[compressor]
type = "positive-rules"

[diagnoser]
type = "llama-cpp"

[diagnoser.kwargs]
model_name = "experiments/tuned-Q4_K_M.gguf"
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

Aquí el diagnoser usa `$MODELS_DIR/experiments/tuned-Q4_K_M.gguf`. Para usar el
modelo congelado, sustituye `model_name` por `asset = "models.tuned"`.
`asset` y `model_name` son mutuamente excluyentes. Solo los componentes `llama-cpp`
aceptan assets GGUF; el tokenizador Hugging Face acepta un directorio local mediante
`model_name`. No descarga ni acepta instrucciones de código remoto desde el TOML.

## Recursos congelados

`models.base` y `models.tuned` se traducen con `revision` y `filename` del manifiesto:

```text
$MODELS_DIR/models-v1.0.0/base-Q4_K_M.gguf
$MODELS_DIR/models-v1.0.0/tuned-Q4_K_M.gguf
```

Por defecto `MODELS_DIR` es `~/.local/share/ci-triage/models`; `XDG_DATA_HOME`,
`ARTIFACTS_DIR` y `MODELS_DIR` permiten cambiarlo según `ci_triage.paths`.
Las releases de modelos y `scripts/download_models.py`/`scripts/verify_assets.py`
todavía no están implementados. Se asumen modelos ya adquiridos y verificados.
Mientras tanto, coloca las copias disponibles en esas rutas o usa `model_name`
para apuntar a una exportación propia. No se inventan URLs ni hashes: los `...`
del manifiesto permanecen como placeholders. `make setup` aún depende de esos
scripts pendientes; usa la instalación de dependencias indicada en el README.

La factoría comprueba la existencia de todos los archivos antes de instanciar el
primer componente; no descarga, modifica el manifiesto ni calcula hashes por
petición. La verificación de integridad pertenece a la adquisición. Evaluación
sí calcula hashes de los archivos usados para registrar su procedencia.

## Validación y presupuesto

`load_pipeline_config()` valida estructura, categorías registradas, firmas y tipos
de argumentos y relaciones como `0 < max_tokens < n_ctx`, sin instanciar componentes
ni importar `torch`, `transformers` o `llama_cpp`. Los argumentos por defecto se
obtienen de las firmas reales. Se rechazan campos desconocidos.

`build_pipeline()` vuelve a validar la configuración, resuelve assets, comprueba
archivos y construye los objetos. El presupuesto exacto del prompt se verifica
cuando está disponible el tokenizador del backend, antes de devolver el pipeline.
Un error de inicialización no se convierte en un resultado de diagnóstico.

- `compression_max_tokens`: máximo solicitado para el log.
- `n_ctx`: capacidad total del contexto.
- `diagnoser.kwargs.max_tokens`: reserva de generación.

El prompt compartido de `qwen_prompt.py` descuenta instrucciones y plantilla y
reserva la respuesta. El diagnosticador conserva los tokens fijos del prompt para
no tokenizarlos de nuevo en cada petición; no cambia el formato usado en SFT. El presupuesto efectivo puede ser menor de 4096 aunque el TOML
solicite 4096. `IdentityCompressor` sigue conservando todo el log: puede exceder el
presupuesto; el diagnoser mantiene su comprobación final de contexto.

Los pipelines Qwen comparten parámetros, compresor y política;
solo cambian nombre, identificación del modelo y pesos. Los tres pipelines de
reglas solo cambian nombre y compresor. Los umbrales permanecen en 0.8/0.95.

## Evaluación y exportación

```toml
seed = 42
pipelines = ["positive-rules", "qwen3-base", "qwen3-tuned"]
```

```bash
make eval EVAL_CONFIG=evaluation/configs/production.toml \
  EVAL_OUTPUT=evaluation/results/production_train_v1
```

El split sigue siendo un argumento del evaluador. Solo se evalúan pipelines
completos, construidos mediante la factoría común. `comparison.toml` exportado
referencia `base-pipeline.toml` y `tuned-pipeline.toml`, que apuntan a los archivos
de esa exportación. Con diagnóstico llama-cpp, la compresión usa el vocabulario
del propio diagnosticador y no se instancia un segundo GGUF para tokenizar.
Los recursos declarados siguen validándose antes de construir el pipeline.
La evaluación permite reanudar y regenerar informes sin inferencia; consulta
[evaluación](../evaluation/README.md).

## Registrar un componente

1. Implementa el protocolo correspondiente en el núcleo, con imports de backends
   pesados dentro del constructor o del método que los necesite.
2. Añade una referencia interna fija a su categoría en `configuration/registry.py`.
3. Añade validaciones semánticas específicas si la firma no basta y, si introduce
   recursos nuevos, su resolución explícita en la factoría.
4. Añade pruebas de validación sin pesos y construcción con un backend simulado.

Los registros son mapas inmutables separados por categoría. No existe registro
por efectos secundarios, descubrimiento de plugins ni imports arbitrarios desde
los TOML. `CharacterTokenizer` vive únicamente en tests; la referencia de escalar
siempre se calcula analíticamente. Se ha retirado el catálogo experimental de
factorías Python arbitrarias.
