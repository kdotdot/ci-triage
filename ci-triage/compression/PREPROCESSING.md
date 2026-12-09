# Log Preprocessing: Mathematical Formulation

Documentación de la implementación v0 en `preprocess.py` y `diagnostic_patterns.py`. El preprocesador es determinista y extractivo: no utiliza otro LLM, embeddings ni resúmenes generativos. Los parámetros son hipótesis iniciales, pendientes de validación experimental. Se distingue el comportamiento implementado de las mejoras pendientes.

## 1. Problem definition

Sea el log original $L=(l_1,\ldots,l_n)$, una secuencia ordenada de líneas físicas. Tras la normalización, indexación y expansión de anclas diagnósticas, obtenemos los bloques candidatos $\mathcal B$.

El objetivo de diseño es conservar información diagnóstica bajo un presupuesto de tokens. Como aproximación de utilidad, después de la deduplicación, podemos escribir:

$$
U(A)=\sum_{b\in A}R(b)
$$

$$
A^*=\underset{A\subseteq\mathcal B}{\arg\max}\ U(A)
\qquad \text{subject to}\qquad
T(\operatorname{render}(A))\leq T_{\max}
$$

Donde $R(b)$ es la relevancia diagnóstica del bloque, $T(x)$ es el número de tokens del texto $x$ y $T_{\max}=4096$ por defecto. Esta utilidad es una aproximación conceptual, no una medida de información causal real: puede premiar bloques parcialmente redundantes. El código no calcula $U(A)$ ni resuelve la optimización exacta; aplica un ranking fijo y una selección greedy.

El presupuesto corresponde al log procesado incluyendo numeración y saltos de línea, no al prompt completo, metadatos ni tokens de generación.

## 2. Normalization and indexing

`preprocess_log()` separa el texto por `\n`, aplica `normalize()` y después `index_log()`.

Para cada línea, la normalización $\nu(l_i)$ realiza, en este orden:

1. Elimina un `\r` final.
2. Elimina el BOM (`\ufeff`) únicamente al principio de la primera línea.
3. Elimina las secuencias ANSI CSI reconocidas por `ANSI_PATTERN`.
4. Elimina, como máximo, un timestamp ISO UTC inicial reconocido por `TIMESTAMP_PATTERN`.

No se eliminan líneas vacías durante `normalize()`, ni se generalizan rutas, números, versiones, nombres de tests o indentación. No se eliminan todas las posibles secuencias de control, solo las reconocidas por la expresión regular implementada.

La representación indexada de la línea original $i$ es:

$$
x_i=\operatorname{str}(i)\;\Vert\;\text{space}\;\Vert\;\nu(l_i)
$$

Los índices visibles son de base 1. Las posiciones internas de las listas son de base 0. No se modifica el log original. Para producir `evidence.text` literal habrá que recuperar la línea del log original a partir de su índice; el texto normalizado no es necesariamente idéntico al original.

**Estado actual:** la comprobación `if log[-1] == "\n"` posterior a `split("\n")` no elimina el elemento vacío terminal. Puede aparecer una línea numerada adicional no correspondiente a una línea física; véase la sección 17. Las fórmulas de segmentación siguientes usan $n$ como longitud de la lista efectivamente recibida por `build_blocks()`.

## 3. Diagnostic relevance

Sea $\mathcal P=\{(p_i,w_i)\}_{i=1}^{m}$ la colección de patrones diagnósticos ponderados, con $m=87$ y $w_i\in[0,1]$. El catálogo y sus reglas de precedencia están documentados en `diagnostic_patterns.md`.

`line_relevance()` evalúa cada línea normalizada sin su número de línea. Sea $I(l)$ el conjunto de reglas efectivas tras aplicar `match_diagnostics()` (incluidas las excepciones para mensajes terminales y patrones de respaldo).

$$
r(l)=\max\left(\{w_i:i\in I(l)\}\cup\{0\}\right)
$$

$$
R(b)=\max_{l\in b}r(l)\in[0,1]
$$

Se utiliza el máximo, no la suma. `build_blocks()` calcula el vector de scores una sola vez por log y lo reutiliza para calcular la relevancia de cada ventana y cada fusión.

La relevancia incorpora implícitamente la especificidad del diagnóstico a través de los pesos de las reglas. Por simplicidad, no se implementan funciones independientes de especificidad $S(b)$, contexto $C(b)$, calidad combinada $Q(b)$ ni novedad $N(b\mid A)$. Si se desea usar la notación de calidad intrínseca anterior, en esta versión $Q(b)=R(b)$.

Los nueve patrones estructurales de `CONTEXT_PATTERNS` están definidos, pero no se utilizan en el preprocesador actual. No existe segmentación por step ni inferencia de su estado.

## 4. Block construction

### 4.1. Adaptive anchor threshold

Sea $r_{\max}=\max_{1\leq i\leq n}r(l_i)$ cuando el log contiene líneas. `build_blocks()` elige el umbral más alto para el que hay al menos una coincidencia:

$$
\tau_R=\max\{\tau\in\{0.70,0.30,0.20\}:r_{\max}\geq\tau\}
$$

Si el conjunto es vacío, no se generan bloques y se devuelve `([], None)`. En caso contrario:

$$
\mathcal D=\{i\in\{0,\ldots,n-1\}:r(l_{i+1})\geq\tau_R\}
$$

Solo se reduce el umbral si no existe ninguna línea que alcance el nivel superior. No se baja el umbral para rellenar el presupuesto tras la selección.

### 4.2. Fixed context windows

Para cada ancla de posición interna $i\in\mathcal D$, se genera una ventana semiabierta $[s_i,e_i)$:

$$
s_i=\max(0,i-w_{\mathrm{before}})
$$

$$
e_i=\min(n,i+w_{\mathrm{after}}+1)
$$

Con $w_{\mathrm{before}}=3$ y $w_{\mathrm{after}}=8$, cada ventana inicial contiene como máximo 12 líneas. Todas las líneas del intervalo se conservan como candidatas, incluso las que tienen score cero.

### 4.3. Bounded merging

Las ventanas se recorren en orden de sus anclas. Si el bloque anterior es $[s,e)$ y la nueva ventana es $[s_i,e_i)$, se fusionan exclusivamente cuando:

$$
s_i<e\quad\land\quad \max(e,e_i)-s\leq L_{\max}
$$

Con $L_{\max}=32$ líneas. La fusión produce:

$$
b_{\mathrm{merged}}=[s,\max(e,e_i))
$$

$$
R(b_{\mathrm{merged}})=\max(R(b),R(b_i))
$$

Las ventanas contiguas sin solapamiento no se fusionan. Si la fusión excede el máximo, se añade un bloque nuevo que puede solaparse con el anterior. El límite se expresa en líneas, no en tokens; una línea individual puede ser muy extensa.

### 4.4. Block representation

```python
@dataclass(slots=True)
class Block:
    start: int
    end: int
    relevance: float
    tokens: int = 0
    priority: float = 0.0
```

`start` y `end` son posiciones de la lista indexada, con `end` exclusivo. Los bloques no contienen copias permanentes del texto. `tokens` y `priority` se calculan más adelante.

`build_blocks()` devuelve `(blocks, threshold)`, aunque su anotación de retorno actual indica únicamente `list[Block]`.

## 5. Positional fallback (head + tail)

Se invoca `positional_fallback()` si no se generan bloques diagnósticos o si ninguno supera la selección presupuestaria. Es un mecanismo independiente del ranking y no una etapa aplicada a todos los logs.

Sea $B=T_{\max}$ y $\rho=0.20$ (`head_ratio`). Los presupuestos son:

$$
B_h=\lfloor\rho B\rfloor
$$

$$
B_t=B-\widehat T_h
$$

Donde $\widehat T_h$ es el coste acumulado de las líneas aceptadas del principio. Se estima el coste de cada línea indexada mediante $T(x_i\Vert\text{newline})$. Se recorre el principio hasta que la siguiente línea no cabe; después se recorre el final en orden inverso, sin cruzar las posiciones ya retenidas por head. El sobrante de head se transfiere a tail.

Finalmente se invierte tail y se concatenan ambas listas con saltos de línea, manteniendo el orden cronológico. El diseño prevé verificar el coste exacto y, si se excede el límite, retirar líneas del final de head y luego del principio de tail.

**Estado actual:** el algoritmo está escrito, pero dos llamadas a `count_tokens()` omiten el argumento `tokenizer`, de modo que la rama no funciona correctamente hasta corregirlas (sección 17). Aun corregida, la selección de líneas completas puede devolver una salida vacía si las líneas de los extremos no caben. No existe recorte parcial de líneas.

## 6. Exact block deduplication (diagnostic signature)

La firma de cada bloque es una tupla ordenada de su contenido normalizado sin numeración:

$$
\sigma(b)=\big(\nu(l_{s+1}),\ldots,\nu(l_e)\big)
\qquad b=[s,e)
$$

$$
b_i\sim b_j\iff\sigma(b_i)=\sigma(b_j)
$$

`deduplicate_blocks()` utiliza `dict[tuple[str, ...], Block]`: Python aplica hashing y comprueba la igualdad de las claves. No se calcula SHA-256 ni similitud aproximada.

Para cada grupo de firmas iguales $g$, se conserva el representante de mayor relevancia:

$$
b_g^*=\underset{b\in g}{\arg\max}\ R(b)
$$

Si hay empate, se mantiene el primero encontrado (en el orden de entrada de `build_blocks()`). La numeración del bloque conservado permanece intacta. No se registra el número de apariciones ni se distingue entre steps con contenido idéntico. La deduplicación puede eliminar una aparición concreta que haya sido anotada como evidencia, aunque preserve su texto en otra posición.

La deduplicación de contenido es distinta de la eliminación de solapamientos posicionales, que se realiza en la selección y el renderizado. No hay deduplicación entre logs en esta función; la separación del dataset es independiente.

## 7. Block ranking

`rank_blocks()` tokeniza cada bloque deduplicado, incluyendo índices y saltos de línea internos:

$$
T(b)=T(\operatorname{render}(\{b\}))
$$

La prioridad estática es:

$$
\boxed{P(b)=\frac{R(b)}{\max(1,T(b))^\alpha}}
$$

Con $\alpha\in[0,1]$ y $\alpha=0.5$ por defecto. Con $\alpha=0$ solo se utiliza relevancia; con $\alpha=1$ se favorece la relevancia por token. El valor intermedio penaliza la longitud sin imponer la densidad máxima.

`rank_blocks()` almacena `tokens` y `priority` en cada `Block`, y ordena ascendentemente por la clave:

```python
(-b.priority, -b.relevance, b.tokens, b.start)
```

La prioridad no se recalcula durante la selección. Los bloques cortos con poca relevancia pueden adelantar a diagnósticos largos más informativos; este efecto debe evaluarse sobre datos de desarrollo.

## 8. Chronological rendering and overlap removal

Para un bloque $b=[s,e)$, sea $I(b)=\{s,s+1,\ldots,e-1\}$ su conjunto de posiciones. Las posiciones de un conjunto seleccionado son:

$$
I(A)=\bigcup_{b\in A}I(b)
$$

Si $(j_1,\ldots,j_q)=\operatorname{sort}(I(A))$, con posiciones de base 0:

$$
\operatorname{render}(A)=\operatorname{join}_{\text{newline}}(x_{j_1+1},\ldots,x_{j_q+1})
$$

`render_blocks()` implementa esta unión con un conjunto de índices y los ordena antes de concatenar. Cada posición aparece una sola vez. No se añaden marcadores sintéticos de omisión; los saltos en la numeración revelan las regiones descartadas.

## 9. Token-budget selection

### 9.1. Exact incremental token cost

El coste incremental real de añadir un bloque sería:

$$
c(b\mid A)=T(\operatorname{render}(A\cup\{b\}))-T(\operatorname{render}(A))
$$

La tokenización de una concatenación no es necesariamente aditiva. El coste real depende de los solapamientos, los separadores y las fronteras de tokenización.

### 9.2. Estimated cost used by the implementation

Sea $J=I(A)$ el conjunto de posiciones ya seleccionadas y $D(b\mid A)=I(b)\setminus J$ las nuevas posiciones. Si $D=\varnothing$, el bloque se omite. En otro caso:

$$
\widehat c(b\mid A)=
\begin{cases}
T(b)+\mathbb{1}[A\ne\varnothing] & D=I(b)\\
T(\operatorname{renderLines}(D))+\mathbb{1}[A\ne\varnothing] & \varnothing\ne D\subsetneq I(b)
\end{cases}
$$

`renderLines(D)` concatena las líneas indexadas correspondientes a $D$ en orden ascendente de posición. El término indicador es la estimación de un token separador cuando ya hay bloques seleccionados. Se reutiliza el coste del ranking cuando no hay solapamiento; si lo hay, se tokenizan únicamente las nuevas líneas.

### 9.3. Greedy selection and final verification

Se inicializa $A=\varnothing$, $J=\varnothing$ y $\widehat T=0$. Se recorren una sola vez los bloques ordenados según la sección 7. Un candidato con líneas nuevas se acepta si:

$$
\widehat T+\widehat c(b\mid A)\leq T_{\max}
$$

Entonces:

$$
A\leftarrow A\cup\{b\},\qquad
J\leftarrow J\cup I(b),\qquad
\widehat T\leftarrow\widehat T+\widehat c(b\mid A)
$$

Si un bloque no cabe, se omite y se continúa con el siguiente. No hay reintentos de candidatos rechazados ni ranking dinámico. Al terminar el recorrido, se tokeniza la salida renderizada completa. Mientras supere el presupuesto, se retira el último bloque aceptado (el de menor prioridad en la lista de selección) y se comprueba de nuevo.

La rama de bloques garantiza, para un tokenizador Qwen3 válido y presupuesto positivo, que una selección no vacía devuelta satisface:

$$
T(\operatorname{render}(A))\leq T_{\max}
$$

Si la selección queda vacía, se invoca el fallback posicional, cuyo fallo actual se documenta en la sección 17. La selección es heurística: puede rechazar bloques que realmente cabrían, no garantiza el óptimo global y no rellena el espacio liberado durante la comprobación final. Los bloques individuales que no caben se descartan enteros.

## 10. Pipeline and tokenizer

```text
Raw log (str)
  -> split by LF
  -> normalize
  -> index_log
  -> build_blocks (scores, adaptive threshold, fixed windows, bounded merging)
       | no blocks -> positional_fallback
  -> deduplicate_blocks
  -> rank_blocks
  -> select_blocks (includes exact final budget verification)
       | no selected blocks -> positional_fallback
  -> render_blocks
  -> processed log (str)
```

El ejemplo de ejecución del módulo instancia `AutoTokenizer` una vez desde:

```python
model_path = Path(os.environ["MODELS_DIR"]).expanduser() / "Qwen/Qwen3-1.7B"
tokenizer = AutoTokenizer.from_pretrained(
    model_path, local_files_only=True, use_fast=True
)
```

Todos los recuentos emplean `add_special_tokens=False`. No se cargan los pesos del modelo. El tokenizador debe coincidir con el del modelo que recibe el log. La comprobación de tokens del prompt total es responsabilidad de la etapa de inferencia.

`compression_metrics()` es una función separada de `preprocess_log()`: tokenizar el log crudo completo para medir compresión no es necesario para la inferencia.

## 11. Default parameters

| Parámetro | Valor inicial | Función |
|---|---:|---|
| `max_tokens` | 4096 | Presupuesto del log procesado |
| Umbrales de relevancia | 0.70, 0.30, 0.20 | Detección progresiva de anclas |
| `before` | 3 | Líneas anteriores a un ancla |
| `after` | 8 | Líneas posteriores a un ancla |
| `max_block_lines` | 32 | Máximo de líneas tras fusión |
| `alpha` | 0.5 | Penalización por longitud |
| `head_ratio` | 0.20 | Proporción inicial de tokens para head |
| Pesos $w_i$ | Según catálogo | Relevancia de las 87 reglas |

`preprocess_log()` solo expone directamente `max_tokens` y el tokenizador; el resto son valores por defecto de funciones internas o constantes locales. No existe actualmente un máximo de tokens por bloque independiente del presupuesto global.

## 12. Computational complexity

Sean $n$ el número de líneas, $m$ el número de caracteres del log, $p$ el número de reglas, $k$ el número de bloques candidatos, $M$ el volumen total de caracteres de los bloques tokenizados y $s$ el número de posiciones seleccionadas.

| Etapa | Coste aproximado |
|---|---|
| Normalización e indexación | Lineal en el volumen de texto leído y generado |
| Detección de anclas | $O(mp)$ suponiendo búsquedas regex de coste lineal |
| Ventanas y fusión | $O(n)$ con tamaños de ventana fijos |
| Deduplicación | Esperado lineal en el volumen de texto de los bloques candidatos |
| Ranking | Tokenización de $M$ caracteres y ordenación $O(k\log k)$ |
| Selección | $O(kL_{\max})$ consultas esperadas de índices más tokenizaciones adicionales y comprobaciones finales |
| Renderizado | $O(s\log s)$ para ordenar posiciones, más construcción del texto |

Estas son estimaciones, no garantías de complejidad del motor de expresiones regulares o del tokenizador. El código materializa el log dividido, las representaciones normalizada e indexada, los scores y las firmas de los candidatos; no es una implementación streaming. Tampoco evita tokenizar todos los bloques únicos aunque solo se seleccionen unos pocos. El peor caso de tiempo y memoria debe medirse con los logs grandes de TRAIN y posteriormente con DEV.

## 13. Compression metrics

Sean $L$ el log crudo y $L'$ la salida real del preprocesador, incluyendo índices y saltos de línea. Sea $T(x)$ su recuento de tokens, $C(x)=|x|$ su longitud en caracteres Python y $N(x)$ el recuento físico de líneas:

$$
N(x)=\operatorname{count}(x,\text{LF})+\mathbb{1}[x\ne\epsilon\land x\text{ no termina en LF}]
$$

El código `compression_metrics()` calcula los siguientes campos:

| Campo | Definición |
|---|---|
| `raw_tokens`, `processed_tokens` | $T(L),T(L')$ |
| `raw_lines`, `processed_lines` | $N(L),N(L')$ |
| `raw_chars`, `processed_chars` | $C(L),C(L')$ |
| `compression_ratio` | $T(L)/T(L')$ |
| `token_reduction_rate` | $1-T(L')/T(L)$ |
| `token_retention_rate` | $T(L')/T(L)$ |
| `line_reduction_rate` | $1-N(L')/N(L)$ |
| `line_retention_rate` | $N(L')/N(L)$ |
| `character_reduction_rate` | $1-C(L')/C(L)$ |
| `max_tokens` | $T_{\max}$ |
| `budget_utilization` | $T(L')/T_{\max}$ |
| `remaining_tokens` | $T_{\max}-T(L')$ |
| `within_budget` | $T(L')\leq T_{\max}$ |

Las divisiones con denominador cero devuelven `None` en las tasas y ratios correspondientes. `max_tokens` debe ser positivo. Los valores de reducción y retención son proporciones, no porcentajes; pueden indicar expansión si la numeración incrementa el tamaño. El recuento de caracteres no equivale a bytes UTF-8. La retención de líneas es un recuento textual y no una comparación de identificadores; una línea vacía terminal numerada indebidamente puede distorsionarlo.

### Dataset-level aggregation (pending)

La auditoría futura distinguirá la reducción macro (cada muestra pesa lo mismo) de la micro (cada token original pesa lo mismo):

$$
TRR_{\mathrm{macro}}=\frac{1}{M_+}\sum_{i:T(L_i)>0}\left(1-\frac{T(L_i')}{T(L_i)}\right)
$$

$$
TRR_{\mathrm{micro}}=1-\frac{\sum_i T(L_i')}{\sum_i T(L_i)}
$$

$M_+$ es el número de logs con tokens originales positivos. Las métricas se dejan indefinidas cuando sus denominadores son cero. El agregado micro considera todas las muestras procesadas, incluidas las de tamaño original cero si las hubiera. Se documentarán las muestras excluidas o fallidas, sin tratarlas como éxitos.

También se medirán percentiles de tokens finales y compresión, uso del presupuesto, cumplimiento del límite, tasa de salidas vacías, tasa de errores, latencia, memoria y tasas de fallback (umbral reducido y head + tail por separado). Estas métricas agregadas y el registro estructurado de fallback no están implementados en `compression_metrics()`.

---

## 14. Diagnostic evidence retention

**Pendiente de implementación tras el etiquetado manual.** Esta sección conserva las definiciones previstas; el preprocesador actual no calcula estas métricas.

Sea $E_i$ el conjunto de identificadores de líneas de
evidencia verificadas de la muestra $i$.

Sea $I_i$ el conjunto de identificadores originales
conservados por el preprocesador.

### Evidence recall

$$
ER_i =
\frac{|E_i \cap I_i|}
{|E_i|}
$$

### Evidence precision

$$
EP_i =
\frac{|E_i \cap I_i|}
{|I_i|}
$$

### Mean evidence recall

$$
ER_{\text{macro}} =
\frac{1}{M}
\sum_{i=1}^{M} ER_i
$$

Donde $M$ es el número de muestras con evidencias
verificadas no vacías.

Las métricas con denominador cero se consideran
indefinidas y se contabilizan por separado.

Evidence recall será la métrica principal de recuperación,
puesto que las anotaciones humanas pueden no contener
todas las líneas diagnósticamente útiles.

La recuperación se medirá sobre identificadores originales válidos, no por mera igualdad textual. Una evidencia duplicada que se conserva en otra posición puede reducir el recall estricto aunque su información sobreviva. Las etiquetas verificadas pueden no ser exhaustivas, por lo que evidence precision no debe interpretarse como una medida completa de ruido diagnóstico.

---

## 15. Hyperparameter optimization (pending)

El espacio de parámetros previsto para evaluar la implementación simplificada es:

$$
\theta=(\mathbf w,\boldsymbol\tau,w_{\mathrm{before}},w_{\mathrm{after}},L_{\max},\alpha,\rho)
$$

Donde $\mathbf w$ son los pesos de las reglas y $\boldsymbol\tau$ los umbrales de anclas. El presupuesto $T_{\max}=4096$ permanece fijo para la comparación principal; se podrán evaluar otros presupuestos como experimentos separados. No se ha implementado una búsqueda de hiperparámetros.

Tras el etiquetado manual, el objetivo inicial de optimización será:

$$
\theta^*=\underset{\theta}{\arg\max}\ ER_{\mathrm{macro}}(\theta)
$$

Sujeto a:

$$
T(L_i'(\theta))\leq4096\quad\forall i
$$

Para evitar optimizar la compresión a costa de la calidad, la selección definitiva también debe considerar Classification Macro-F1, false retry rate, expected cost per 100 failures, preprocessing latency y peak process memory. La recuperación de evidencias es una métrica intermedia, no una demostración suficiente de calidad de clasificación o seguridad de las acciones.

Comparar inicialmente configuraciones sencillas y realizar ablaciones (por ejemplo, $\alpha=0$ frente a $0.5$, deduplicación activada frente a desactivada, y head + tail como baseline). No reintroducir especificidad, contexto independiente o deduplicación aproximada sin evidencia de mejora.

## 16. Data leakage prevention

- Descubrir, revisar y ampliar los patrones diagnósticos exclusivamente mediante TRAIN. No inspeccionar DEV o EVAL para descubrir nuevas regex.
- Ajustar pesos y otros hiperparámetros utilizando TRAIN y métricas de DEV; reservar EVAL para la evaluación final del sistema congelado.
- Utilizar los manifiestos agrupados y congelados en `$DATASETS_DIR/raw_gh_logs/audit/splits/`. Para el desarrollo, utilizar `train_manifest.jsonl`; `dev_manifest.jsonl` para validación, y `eval_manifest.jsonl` solo para la evaluación final.
- No utilizar metadatos retrospectivos del profesor, evidencias gold ni información de otros intentos no disponible en la petición para el preprocesamiento durante inferencia. Las anotaciones gold se utilizan en la auditoría posterior, no para seleccionar bloques durante inferencia.
- El ejemplo `__main__` actual de `preprocess.py` lee la primera muestra de `dev_manifest.jsonl` y la imprime. Para desarrollar patrones, debe cambiarse a TRAIN antes de nuevas inspecciones. Si ya se ha usado DEV para incorporar reglas (por ejemplo, APT), documentar esa exposición y no presentar dicho conjunto como una validación independiente de esas decisiones.

## 17. Current limitations and pending fixes

La documentación anterior refleja la versión adjunta de los archivos Python. No se han modificado en esta actualización documental.

| Hallazgo | Comportamiento actual y corrección pendiente |
|---|---|
| Fallback posicional | En el bucle tail y la comprobación final se llama a `count_tokens(text)` sin pasar `tokenizer`. Deben ser `count_tokens(tokenizer, line + "\n")` y `count_tokens(tokenizer, result)`. De lo contrario se produce `TypeError`. |
| Línea terminal vacía | `split("\n")` produce `""`, no `"\n"`, como último elemento cuando el texto termina en LF. Sustituir la comprobación por `if log[-1] == "": log.pop()`. Esto también permite representar el log vacío como lista vacía. |
| Validación de presupuesto | `preprocess_log()` rechaza solo `max_tokens < 0`, mientras que selección, fallback y métricas rechazan también cero. Unificar con `max_tokens <= 0`. |
| Anotación de retorno | `build_blocks()` devuelve una tupla `(blocks, threshold)`; su anotación debe ser `tuple[list[Block], float \| None]` (la barra de la unión aparece escapada por Markdown). |
| Salidas de depuración | `preprocess_log()` imprime la lista de bloques y el umbral; el ejemplo imprime el path, log y métricas. Retirar o dirigir la depuración a stderr antes de una CLI de salida JSON exclusiva. |
| Líneas o bloques muy largos | No se fragmentan; pueden consumir mucho tiempo de tokenización, descartarse enteros o provocar una salida vacía incluso después de reparar el fallback. |
| Cobertura diagnóstica | No hay garantía de que se retenga la causa real, ni de que el catálogo detecte todos los formatos. No se reserva presupuesto específico para comandos, mensajes terminales ni steps. |
| Presupuesto | La rama diagnóstica verifica el límite exacto. No se considera garantizado el funcionamiento de extremo a extremo hasta reparar y probar la rama fallback. |
| Rendimiento | No se han medido aquí tiempos ni memoria sobre el dataset real o el hardware objetivo. |

Se comprobó mediante un tokenizador sintético que la rama sin anclas reproduce el `TypeError` del fallback y que una entrada diagnóstica terminada en LF puede conservar la numeración de una línea vacía adicional. No se ha ejecutado inferencia ni una auditoría de compresión sobre Qwen3 o los logs reales.
