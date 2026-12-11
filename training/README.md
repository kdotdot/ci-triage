# Prueba de concepto: LoRA → GGUF → evaluación

Se ajusta Qwen3-1.7B durante **3 épocas**, usando exclusivamente TRAIN, sin
validación durante entrenamiento ni early stopping. Solo prompt y padding tienen
labels `-100`; se supervisa el JSON de respuesta y su EOS.

El modelo produce `cause`, `evidence_lines`, `root_cause` y `proposed_action`.
**No predice confianza.** El diagnosticador añade siempre `confidence=1.0`, también
a las salidas `unknown` de fallback. Es una constante metodológica, no una
probabilidad. La política de decisión mantiene su lógica actual.

## Preparación

Ejecuta desde la raíz con un entorno que tenga el proyecto instalado y una GPU CUDA
con BF16 para entrenar. Instala el build de PyTorch apropiado para tu CUDA y después:

```bash
python -m pip install -e '.[inference]' -r training/requirements.txt
```

Necesitas el modelo HF original en `MODELS_DIR/Qwen/Qwen3-1.7B` y su tokenizador
GGUF en `MODELS_DIR/ggml-org/Qwen3-1.7B-GGUF/Qwen3-1.7B-Q4_K_M.gguf`.
`--hf-model` y `--model` aceptan también rutas absolutas. Antes de entrenar se
comparan los IDs de tokens HF/GGUF de todos los ejemplos incluidos.

Para exportar necesitas un checkout de llama.cpp con las dependencias de su
`convert_hf_to_gguf.py` instaladas en el mismo entorno Python y el ejecutable
`build/bin/llama-quantize` compilado. La exportación fusiona en CPU el adaptador
con el modelo original; requiere RAM y disco para los pesos fusionados y los GGUF
F16 intermedios. Estos archivos se conservan para inspección.

## Auditar sin entrenar

```bash
python training/train-lora.py --analyze-only \
  --dataset-dir /ruta/failed_gh_ci \
  --output-dir artifacts/lora-audit
```

La auditoría contabiliza los ejemplos excluidos y los tokens. Por defecto excluye
los ejemplos que pierden parte de su evidencia anotada. Se mantiene la opción
`--allow-partial-evidence` para experimentos explícitos.

## Entrenar y exportar ambos modelos

```bash
python training/train-lora.py \
  --dataset-dir /ruta/failed_gh_ci \
  --llama-cpp-dir /ruta/llama.cpp \
  --output-dir artifacts/lora-poc-v1 \
  --n-ctx 4096 --max-tokens 192 --compression-tokens 4096 \
  --quantization Q4_K_M --n-threads 8
```

La compresión recibe como presupuesto el mínimo entre `--compression-tokens` y
`n_ctx - tokens_del_prompt_vacío - max_tokens`. Se cuentan las líneas en el mismo
formato `n contenido` y con el vocabulario utilizado en inferencia. El pipeline y
la evaluación por etapas aplican esta misma reserva automáticamente. El diagnosticador
conserva su comprobación final del tamaño del prompt, por si un compresor ignora el límite.

Después del entrenamiento se lanza `export_gguf.py`. Se fusiona el adaptador mediante
PEFT y se convierten **tanto el modelo base HF como el ajustado** a F16 GGUF antes
de aplicar la misma cuantización. No se reutiliza el GGUF descargado como control
final: ambos controles salen del mismo modelo HF y de las mismas herramientas.
La fusión utiliza la [API de PEFT](https://huggingface.co/docs/peft/developer_guides/checkpoint)
y la conversión el [script de llama.cpp](https://github.com/ggml-org/llama.cpp/blob/master/convert_hf_to_gguf.py).

Resultados:

```text
artifacts/lora-poc-v1/
  audit.json
  training.json
  adapter/
  trainer/
  gguf/
    merged-hf/
    base-F16.gguf
    tuned-F16.gguf
    base-Q4_K_M.gguf
    tuned-Q4_K_M.gguf
    comparison.toml
```

`comparison.toml` define base y ajustado con el mismo compresor, política, contexto,
reserva de salida, hilos y `n_gpu_layers=0`. Ambos usan el mismo prompt sin confianza,
gramática y temperatura cero. Las rutas generadas son absolutas; actualízalas si
trasladas los archivos a otra máquina.

## Evaluar

```bash
python -m evaluation.runner \
  --config artifacts/lora-poc-v1/gguf/comparison.toml \
  --dataset-dir /ruta/failed_gh_ci \
  --split eval --assume-first-triage \
  --output evaluation/results/lora-poc-v1
```

EVAL se utiliza para la comparación final, sin seleccionar checkpoints. El entrenamiento
requiere un entorno con los paquetes de evaluación si quieres ejecutar este comando
allí; también puedes evaluar los GGUF en el entorno habitual del proyecto.

## Exportar un adaptador ya entrenado

```bash
python training/export_gguf.py \
  --adapter artifacts/lora-poc-v1/adapter \
  --hf-model Qwen/Qwen3-1.7B \
  --llama-cpp-dir /ruta/llama.cpp \
  --output-dir artifacts/lora-export-v2 \
  --quantization Q4_K_M
```

El exportador exige un directorio nuevo. Un fallo de conversión o cuantización detiene
el proceso; la configuración comparativa solo se escribe tras producir ambos GGUF.

## Trabajo futuro

- Estimación y calibración de confianza.
- Validación interna, selección de hiperparámetros y early stopping.
- Reproducibilidad completa: versiones fijadas, hashes y snapshots de datos/modelos.
- Separar en las métricas abstención semántica y fallo de generación.
- Identificar las correcciones mecánicas soportadas para `local-fix`.

La implementación conserva semillas, parámetros e informes básicos existentes, sin
ampliar estas cuestiones para el draft.
