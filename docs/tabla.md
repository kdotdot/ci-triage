| experimento | split | intentadas | válidas | errores | reducción_tokens | recall_evidencia | diagnosis_accuracy | diagnosis_macro_f1 | decision_accuracy | decision_macro_f1 | pico_RSS_GB | p95_ms | coste_100 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| flash-lite/identity-frontier | eval | 97 | 96 | 1 | -0.0561 | 1.0000 | 0.7083 | 0.6524 | 0.5938 | 0.4836 | — | 3242.42 | 167.29 |
| flash-lite/head-tail-frontier | eval | 97 | 97 | 0 | 0.9756 | 0.7248 | 0.6495 | 0.5835 | 0.6907 | 0.4883 | — | 1098.25 | 164.33 |
| flash-lite/positive-frontier | eval | 97 | 97 | 0 | 0.9932 | 0.6320 | 0.7113 | 0.6496 | 0.7732 | 0.4786 | — | 1013.11 | 140.88 |
| production_eval/positive-rules | eval | 97 | 97 | 0 | 0.9932 | 0.6320 | 0.5979 | 0.4731 | 0.8557 | 0.3137 | 0.4830 | 554.07 | 118.92 |
| production_eval/qwen3-base-1-7 | eval | 97 | 97 | 0 | 0.9935 | 0.6220 | 0.3402 | 0.3013 | 0.7835 | 0.4112 | 2.9341 | 22075.09 | 112.06 |
| production_eval/qwen3-tuned-1-7 | eval | 97 | 97 | 0 | 0.9935 | 0.6220 | 0.5876 | 0.5208 | 0.8351 | 0.3631 | 2.9378 | 20313.47 | 115.52 |
| production_eval/qwen3-base-0-6 | eval | 97 | 97 | 0 | 0.9935 | 0.6220 | 0.1340 | 0.0818 | 0.5052 | 0.1879 | 1.7714 | 14514.68 | 150.00 |
| production_eval/qwen3-tuned-0-6 | eval | 97 | 97 | 0 | 0.9935 | 0.6220 | 0.3814 | 0.2447 | 0.8454 | 0.2291 | 1.7731 | 14156.07 | 120.00 |

Métricas y coste sobre llamadas válidas; intentadas incluye los errores registrados.
Reducción de tokens y recall de evidencia corresponden a la compresión; fracciones, no porcentajes.
La reducción puede ser negativa si el texto procesado ocupa más tokens que el original.
Macro-F1: siete causas y cuatro acciones, incluyendo clases ausentes con F1=0.
p95_ms: ejecución local o llamada remota para frontera. RSS en GB decimales; — indica dato no disponible.
coste_100: euros por 100 llamadas válidas, sin coste de inferencia/API. local-fix cuesta 0,15 € si la
referencia es lint/local-fix y 1,15 € en otro caso; retry sobre test/type/build añade 3 €.
Cada fila conserva las muestras de su ejecución; combinar directorios no empareja ni fusiona muestras.
