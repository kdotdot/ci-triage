[X] Aniadir Qwen3 sin fine-tuning como diagnosticador
[X] Aniadir Qwen3 con fine-tuning como diagnosticador
    - [X] Indica las horas de GPU que usaste.

[X] Congelar modelos, subir a gh release, y hacer script de descarga de modelos.
[X] Aniadir modelo frontera como diagnosticador

--Final--
[X] Revisar todo el codigo. Revision de bugs.
[X] Unit tests y de integracion para todo
[X] Integration tests
[X] Requisitos del enunciado
    - [Depende del consumidor] El componente nunca decide retry dos veces seguidas para el mismo headSha
    - [NO. TRABAJO FUTURO] Si el triage falla o tarda demasiado, el cliente devuelve escalate. El triage nunca bloquea al sistema que lo llama.
    - [X] Cada línea de evidence existe literalmente en el log, con su número de línea. Un test lo comprueba.
    - [EMPIRICO] Restricción dura: como máximo el 3 % de los fallos reales (test, type, build) termina en retry.
    - [X] Servicio ci-triage con dos formas de uso:
        - [X] i) CLI: ci-triage < log.txt con salida JSON.
        - [X] ii)HTTP: POST /v1/triage, con el contrato de la sección 3.
    - [X] make eval genera una tabla con estas configuraciones:
        - [X] Reglas sin modelo (por ejemplo, expresiones regulares).
        - [X] Modelo local solo con prompting.
        - [X] Modelo local con tu ajuste.
        - [X] Un modelo frontera como referencia. Ejecútalo sobre una muestra si el coste es alto.
    - [EMPIRICO] Memoria del proceso 6 GB como máximo
    - [EMPIRICO] Latencia p95 de 10 s o menos por log, en ese hardware


[] Makefile correcto y actualizado. Make eval genera la tabla
[] Actualizar documentos
    - [X] Datasheet
    - [ ] Decisions
    - [ ] Readme
        - [ ] README con la forma de ejecutar el servicio en tres comandos o menos.
[] Quitar pre-procesador de manual-labeler
[X] Reproducibilidad. Paquetes de Python, dependencias de programas y descarga de assets.




[] Log de tus sesiones con la IA.

[] Probar todo funciona correctamente en mac
[] Setup IA (codex) en mac

--Opcional--
[] SHH a dev machine
