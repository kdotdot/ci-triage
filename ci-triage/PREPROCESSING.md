
# Log Preprocessing: Mathematical Formulation

## 1. Problem definition

Sea un log original compuesto por $n$ líneas:

$$
L = \{l_1, l_2, \ldots, l_n\}
$$

Tras la indexación, normalización, detección de diagnósticos
y expansión contextual, obtenemos un conjunto de bloques
candidatos:

$$
\mathcal{B} = \{b_1, b_2, \ldots, b_k\}
$$

El objetivo es encontrar el subconjunto de bloques $A$
que maximiza la utilidad diagnóstica:

$$
A^* = \underset{A \subseteq \mathcal{B}}{\arg\max}\ U(A)
$$

Sujeto a la restricción:

$$
T(\operatorname{render}(A)) \leq T_{\max}
$$

Donde:

- $U(A)$: utilidad diagnóstica del conjunto seleccionado.
- $T(x)$: número de tokens de $x$ según el tokenizador.
- $\operatorname{render}(A)$: representación textual de los
  bloques seleccionados, incluyendo sus índices originales.
- $T_{\max} = 4096$: presupuesto máximo de tokens del log.

---

## 2. Diagnostic relevance

La relevancia diagnóstica $R(b)$ mide la presencia de
indicadores de fallo dentro de un bloque.

$$
R(b) \in [0,1]
$$

Sea un conjunto de patrones diagnósticos ponderados:

$$
\mathcal{P} = \{(p_1,r_1), \ldots, (p_m,r_m)\}
$$

Donde:

- $p_i$: expresión regular.
- $r_i \in [0,1]$: relevancia asignada al patrón.

Definimos:

$$
R(b) =
\max_{1 \leq i \leq m}
\left(r_i \cdot \mathbb{1}[p_i(b)]\right)
$$

Con:

$$
\mathbb{1}[p_i(b)] =
\begin{cases}
1 & \text{if } p_i \text{ matches } b \\
0 & \text{otherwise}
\end{cases}
$$

Se utiliza el máximo en lugar de la suma para evitar
favorecer artificialmente la repetición de diagnósticos.

---

## ~~3. Diagnostic specificity~~

La especificidad $S(b)$ mide la cantidad de información
concreta que proporciona un bloque sobre el fallo.

$$
S(b) \in [0,1]
$$

Sea un conjunto de características diagnósticas:

$$
\mathcal{F} = \{f_1, f_2, \ldots, f_q\}
$$

Cada característica es una función binaria:

$$
f_i(b) \in \{0,1\}
$$

Definimos:

$$
S(b) =
\frac{\sum_{i=1}^{q} a_i f_i(b)}
{\sum_{i=1}^{q} a_i}
$$

Donde $a_i > 0$ representa la importancia de cada
característica.

Características candidatas:

- Código de error específico.
- Ruta de archivo.
- Número de línea de código.
- Nombre de excepción.
- Nombre de test o función.
- Valores esperados y obtenidos.
- Nombre de dependencia.
- Versión de dependencia.

---

## 4. ~~Contextual relevance~~

La relevancia contextual $C(b)$ mide la importancia de un
bloque atendiendo a su posición y al contexto de ejecución.

$$
C(b) \in [0,1]
$$

### 4.1. Step relevance

$$
C_f(b) =
\begin{cases}
1.0 & \text{failed step} \\
0.5 & \text{unknown step status} \\
0.2 & \text{successful step}
\end{cases}
$$

El estado del step debe inferirse exclusivamente a partir
de información disponible durante la inferencia.

### 4.2. Positional relevance

$$
C_p(b) = \frac{\operatorname{end}(b)}{n}
$$

Donde:

- $\operatorname{end}(b)$: última línea original del bloque.
- $n$: número total de líneas originales del log.

Esta función favorece ligeramente los bloques próximos al
final del log.

### 4.3. Combined contextual relevance

$$
C(b) = \beta_f C_f(b) + \beta_p C_p(b)
$$

Sujeto a:

$$
\beta_f + \beta_p = 1
$$

Configuración inicial:

$$
\beta_f = 0.8,\qquad \beta_p = 0.2
$$

---

## 5. ~~Intrinsic diagnostic quality~~

La calidad diagnóstica intrínseca de un bloque se define
como la combinación ponderada de relevancia, especificidad
y contexto.

$$
Q(b) = w_R R(b) + w_S S(b) + w_C C(b)
$$

Sujeto a:

$$
w_R + w_S + w_C = 1
$$

$$
w_R,w_S,w_C \geq 0
$$

Configuración inicial:

$$
w_R = 0.5,\qquad
w_S = 0.3,\qquad
w_C = 0.2
$$

Por tanto:

$$
Q(b) = 0.5R(b) + 0.3S(b) + 0.2C(b)
$$

Y:

$$
Q(b) \in [0,1]
$$

---

## 6. Diagnostic signature

Cada bloque candidato tiene una firma diagnóstica:

$$
\sigma(b) =
\operatorname{SHA256}(\operatorname{normalize}(b))
$$

La firma excluye los números de línea originales y los
timestamps introducidos por GitHub Actions.

Debe preservar el contenido diagnóstico y, cuando sea
posible, la identidad del contexto de ejecución.

Dos bloques pertenecen al mismo grupo de duplicados si:

$$
b_i \sim b_j
\iff
\sigma(b_i) = \sigma(b_j)
$$

La implementación inicial utiliza únicamente equivalencia
exacta después de la normalización.

---

## 7. ~~Global diagnostic utility~~

Sea $\mathcal{G}$ el conjunto de grupos de bloques
diagnósticamente equivalentes:

$$
\mathcal{G} = \{g_1, g_2, \ldots, g_r\}
$$

La utilidad global de un conjunto seleccionado $A$ es:

$$
U(A) =
\sum_{g \in \mathcal{G}}
\max_{b \in A \cap g} Q(b)
$$

Se establece que:

$$
\max_{b \in \varnothing} Q(b) = 0
$$

Esta formulación recompensa la cobertura de diagnósticos
distintos y evita incrementar artificialmente la utilidad
mediante bloques duplicados.

---

## 8. ~~Marginal diagnostic utility~~

La utilidad marginal de añadir un bloque $b$ al conjunto
seleccionado $A$ se define como:

$$
\Delta U(b \mid A) =
U(A \cup \{b\}) - U(A)
$$

Sea $g(b)$ el grupo diagnóstico al que pertenece $b$.

Entonces:

$$
\Delta U(b \mid A) =
\max\left(
0,\,
Q(b) - \max_{a \in A \cap g(b)} Q(a)
\right)
$$

Un bloque cuyo grupo todavía no está representado aporta
toda su calidad diagnóstica.

Un bloque redundante únicamente aporta utilidad si mejora
la representación existente.

---

## 9. ~~Diagnostic novelty~~

La novedad representa la proporción de calidad diagnóstica
que un bloque aporta respecto al conjunto seleccionado.

$$
N(b \mid A) =
\begin{cases}
\frac{\Delta U(b \mid A)}{Q(b)}
& \text{if } Q(b) > 0 \\
0 & \text{otherwise}
\end{cases}
$$

Por tanto:

$$
N(b \mid A) \in [0,1]
$$

Y se cumple:

$$
\Delta U(b \mid A) = Q(b)N(b \mid A)
$$

Caso particular, si se conserva previamente únicamente
el mejor representante de cada grupo:

$$
N(b \mid A) =
\begin{cases}
1 & \text{if } g(b) \text{ is not represented in } A \\
0 & \text{otherwise}
\end{cases}
$$

---

## 10. Token cost

El coste incremental exacto de incorporar un bloque es:

$$
c(b \mid A) =
T(\operatorname{render}(A \cup \{b\}))
-
T(\operatorname{render}(A))
$$

Esta definición considera:

- Contenido textual del bloque.
- Números de línea originales.
- Separadores.
- Solapamientos con bloques seleccionados.
- Marcadores de omisión.
- Efectos de las fronteras de tokenización.

Para reducir el coste computacional durante el ranking,
se puede utilizar inicialmente una aproximación:

$$
\hat{c}(b) = T(\operatorname{render}(\{b\}))
$$

La restricción final debe comprobarse mediante
tokenización exacta.

---

## 11. Block selection priority

La prioridad de un bloque representa su utilidad marginal
penalizada por su coste en tokens.

$$
P(b \mid A) =
\frac{\Delta U(b \mid A)}
{\max(1,\hat{c}(b))^\alpha}
$$

Equivalentemente:

$$
P(b \mid A) =
\frac{
Q(b)N(b \mid A)
}{
\max(1,\hat{c}(b))^\alpha
}
$$

Sustituyendo la función de calidad:

$$
P(b \mid A) =
\frac{
\left(
w_R R(b) + w_S S(b) + w_C C(b)
\right)
N(b \mid A)
}{
\max(1,\hat{c}(b))^\alpha
}
$$

Donde:

$$
\alpha \in [0,1]
$$

- $\alpha = 0$: no penaliza la longitud.
- $\alpha = 1$: maximiza la utilidad marginal por token.
- $\alpha = 0.5$: compromiso entre utilidad y longitud.

Configuración inicial:

$$
\alpha = 0.5
$$

---

## 12. Greedy selection

Inicializamos:

$$
A_0 = \varnothing
$$

En cada iteración seleccionamos:

$$
b^* =
\underset{
\substack{
b \in \mathcal{B} \setminus A_t \\
T(\operatorname{render}(A_t \cup \{b\}))
\leq T_{\max}
}
}{\arg\max}
P(b \mid A_t)
$$

Actualizamos:

$$
A_{t+1} = A_t \cup \{b^*\}
$$

El algoritmo termina cuando no quedan bloques factibles
con utilidad marginal positiva.

Finalmente, los bloques seleccionados se ordenan según
sus coordenadas originales:

$$
A_{\text{final}} =
\operatorname{sort}(A,\operatorname{start})
$$

La salida debe satisfacer:

$$
T(\operatorname{render}(A_{\text{final}})) \leq 4096
$$

El algoritmo greedy proporciona una solución heurística,
no garantiza el óptimo global.

---

## 13. Compression metrics

### Compression ratio

$$
CR =
\frac{T(L)}
{T(\operatorname{render}(A))}
$$

### Token reduction rate

$$
TRR =
1 -
\frac{T(\operatorname{render}(A))}
{T(L)}
$$

### Line retention rate

$$
LRR =
\frac{|\operatorname{lines}(A)|}
{|L|}
$$

---

## 14. Diagnostic evidence retention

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

---

## 15. Hyperparameter optimization

Definimos el conjunto de hiperparámetros:

$$
\theta =
(w_R,w_S,w_C,\beta_f,\beta_p,\alpha)
$$

El objetivo inicial de optimización es:

$$
\theta^* =
\underset{\theta}{\arg\max}
\ ER_{\text{macro}}(\theta)
$$

Sujeto a:

$$
T(\operatorname{render}(A_i(\theta))) \leq 4096
\quad \forall i
$$

La selección definitiva debe considerar también:

- Classification Macro-F1.
- False retry rate.
- Expected cost per 100 failures.
- Preprocessing latency.
- Peak process memory.

---

## 16. Data leakage prevention

- Los patrones diagnósticos se descubren exclusivamente
  mediante la inspección de TRAIN.
- Las características de especificidad se diseñan
  exclusivamente utilizando TRAIN.
- Los hiperparámetros se ajustan mediante TRAIN y DEV.
- EVAL permanece aislado durante todo el desarrollo.
- La evaluación final se realiza después de congelar
  el preprocesador y sus parámetros.
