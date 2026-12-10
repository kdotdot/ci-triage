#!/usr/bin/env python3
"""Local, offline review of AI CI log annotations (Python 3.10+, standard library)."""

from __future__ import annotations

import argparse
import io
from contextlib import redirect_stdout
import hashlib
import json
import os
import random
import re
import secrets
import subprocess
import sys
import tempfile
import webbrowser
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

CAUSES = ("flaky", "lint", "type", "test", "build", "infra", "unknown")
ACTIONS = ("retry", "local-fix", "escalate", "needs-human")
SCHEMA_VERSION = "1.0"
PAGE_SIZE = 200

sys.path.insert(0, str((Path(__file__).parent / "../../ci-triage").resolve()))


def digest(data):
    return hashlib.sha256(data).hexdigest()


def record_path(directory, sid):
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", sid)[:100]
    return directory / f"{slug}-{digest(sid.encode())[:16]}.json"


def read_jsonl(path, key):
    rows = {}
    with path.open(encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            if (
                not isinstance(row, dict)
                or not isinstance(row.get(key), str)
                or not row[key]
                or row[key] in rows
            ):
                raise ValueError(f"{path}:{n}: ID missing or duplicated ({key})")
            rows[row[key]] = row
    return rows


def read_log(root, row):
    raw_root = (root / "raw_gh_logs").resolve()
    repo = row["repo"]
    if (
        not isinstance(repo, str)
        or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo)
        or any(p in (".", "..") for p in repo.split("/"))
    ):
        raise ValueError("Invalid repository")
    rel = Path(row["rawPath"])
    path = (root / rel).resolve()
    repo_root = (raw_root / repo).resolve()
    if (
        rel.is_absolute()
        or not repo_root.is_relative_to(raw_root)
        or not path.is_relative_to(repo_root)
        or any(path.is_relative_to(raw_root / x) for x in ("audit", "annotations"))
    ):
        raise ValueError("rawPath outside raw repository logs")
    raw = path.read_bytes()
    if digest(raw) != row.get("sha256"):
        raise ValueError("SHA-256 del log no coincide con el manifiesto; repetir auditoría.")
    parts = raw.split(b"\n")
    ends_in_lf = raw.endswith(b"\n")
    if parts and parts[-1] == b"":
        parts.pop()
    lines = [
        (p.removesuffix(b"\r") if i < len(parts) - 1 or ends_in_lf else p).decode("utf-8")
        for i, p in enumerate(parts)
    ]
    if not lines or len(lines) != row.get("lines"):
        raise ValueError("Número de líneas físicas distinto del manifiesto.")
    return lines


def validate_annotation(annotation, n, meta):
    if not isinstance(annotation, dict) or set(annotation) != {
        "cause",
        "action",
        "rootCause",
        "evidenceLines",
    }:
        raise ValueError("Se requieren exactamente los cuatro campos de FailureAnnotation.")
    cause, action, root, evidence = (
        annotation[k] for k in ("cause", "action", "rootCause", "evidenceLines")
    )
    if cause not in CAUSES or action not in ACTIONS:
        raise ValueError("Selecciona cause y action.")
    if root is not None and (not isinstance(root, str) or not root.strip() or len(root) > 500):
        raise ValueError("rootCause debe ser null o texto no vacío de hasta 500 caracteres.")
    if (
        not isinstance(evidence, list)
        or len(evidence) > 20
        or any(type(i) is not int or not 1 <= i <= n for i in evidence)
    ):
        raise ValueError("evidenceLines: máximo 20 enteros dentro de las líneas originales.")
    if evidence != sorted(set(evidence)):
        raise ValueError("evidenceLines debe estar ordenado y sin duplicados.")
    if action == "retry" and cause not in ("flaky", "infra"):
        raise ValueError("retry requiere cause flaky o infra.")
    if action == "local-fix" and cause != "lint":
        raise ValueError("local-fix requiere cause lint.")
    return annotation


def atomic_save(path, record, replace=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".manual-", suffix=".tmp", dir=path.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(record, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        if replace:
            os.replace(tmp, path)
        else:
            os.link(tmp, path)  # never replace an existing annotation
    finally:
        tmp.unlink(missing_ok=True)


class Dataset:
    def __init__(self, root, audit_dir, output, seed=42, include_suspect=False):
        self.root, self.output = root, output
        manifest_path = audit_dir / "manifest.jsonl"
        teacher_path = audit_dir / "teacher-metadata.jsonl"
        rows = read_jsonl(manifest_path, "id")
        teacher = read_jsonl(teacher_path, "sampleId")
        if rows.keys() != teacher.keys():
            raise ValueError("IDs distintos entre manifiesto y teacher metadata.")
        seen = set()
        for sid, row in rows.items():
            key = (row["repo"].lower(), row["runId"])
            if type(key[1]) is not int or key[1] < 1 or key in seen:
                raise ValueError("El manifiesto no cumple un job-log por repo/run; regenerar 002.")
            seen.add(key)
            meta = teacher[sid].get("metadata")
            if not isinstance(meta, dict) or any(
                k not in meta or meta[k] != row.get(k)
                for k in ("repo", "headSha", "jobName", "runAttempt", "conclusion")
            ):
                raise ValueError(f"Metadatos inconsistentes: {sid}")
        allowed = {"valid", "suspect"} if include_suspect else {"valid"}
        self.rows = {
            sid: row for sid, row in rows.items() if row.get("validationStatus") in allowed
        }
        self.teacher = teacher
        self.ids = sorted(self.rows)
        random.Random(seed).shuffle(self.ids)
        self.cached_id, self.cached_lines = None, None
        self._preprocess_tokenizer = None
        self.records = {}
        self.backup_dir = output / ".teacher-originals"
        for path in sorted(output.glob("*.json")):
            obj = json.loads(path.read_text(encoding="utf-8"))
            if (
                not isinstance(obj, dict)
                or not isinstance(obj.get("sampleId"), str)
                or obj["sampleId"] in self.records
            ):
                raise ValueError(f"Anotación existente inválida o duplicada: {path}")
            self.records[obj["sampleId"]] = path

    def metadata(self, sid):
        return dict(self.teacher[sid]["metadata"])

    def lines(self, sid):
        if sid not in self.rows:
            raise ValueError("Muestra fuera del manifiesto activo.")
        if self.cached_id != sid:
            self.cached_id, self.cached_lines = None, None
            self.cached_lines = read_log(self.root, self.rows[sid])
            self.cached_id = sid
        return self.cached_lines

    def existing(self, sid):
        path = self.records.get(sid, record_path(self.output, sid))
        if not path.exists():
            return None, None, True
        raw = path.read_bytes()
        obj = json.loads(raw)
        if obj.get("sampleId") != sid:
            raise ValueError("El archivo existente tiene otro sampleId.")
        if not isinstance(obj.get("modelName"), str) or not obj["modelName"].strip():
            return None, None, True  # Never review/overwrite manual labels.
        if obj.get("schemaVersion") != SCHEMA_VERSION or obj.get("reviewStatus") not in (
            "unreviewed",
            "verified",
            "corrected",
            "rejected",
        ):
            raise ValueError(f"Formato o reviewStatus no reconocido: {sid}")
        if not isinstance(obj.get("annotation"), dict):
            raise ValueError(f"FailureAnnotation no es un objeto: {sid}")
        # Old reviews without a saved baseline are readable, but not editable.
        locked = (
            obj["reviewStatus"] != "unreviewed" and not record_path(self.backup_dir, sid).is_file()
        )
        return obj, digest(raw), locked

    def original(self, sid, record):
        path = record_path(self.backup_dir, sid)
        if not path.exists():
            return record if record["reviewStatus"] == "unreviewed" else None
        original = json.loads(path.read_bytes())
        if (
            original.get("sampleId") != sid
            or original.get("reviewStatus") != "unreviewed"
            or any(
                original.get(k) != record.get(k)
                for k in ("schemaVersion", "createdAt", "modelName", "promptVersion")
            )
        ):
            raise ValueError("Copia original incompatible con el registro activo.")
        if record["reviewStatus"] == "unreviewed" and original != record:
            raise ValueError("El registro del profesor cambió desde que se creó la copia original.")
        return original

    def listing(self):
        result = []
        for sid in self.ids:
            row = self.rows[sid]
            record, _, blocked = self.existing(sid)
            if record is None:
                continue
            result.append(
                dict(
                    id=sid,
                    repo=row["repo"],
                    runId=str(row["runId"]),
                    job=row.get("jobName"),
                    lines=row["lines"],
                    state=record["reviewStatus"],
                    validation=row["validationStatus"],
                    model=record["modelName"],
                    locked=blocked,
                )
            )
        return result

    def sample(self, sid):
        if sid not in self.rows:
            raise ValueError("Muestra fuera del manifiesto activo.")
        record, revision, blocked = self.existing(sid)
        if record is None:
            raise ValueError("No hay anotación de IA para revisar.")
        lines = self.lines(sid)
        row = self.rows[sid]
        return dict(
            id=sid,
            total=len(lines),
            record=record,
            original=self.original(sid, record),
            revision=revision,
            locked=blocked,
            metadata=self.metadata(sid),
            info={
                k: row.get(k)
                for k in (
                    "repo",
                    "jobName",
                    "workflowName",
                    "runId",
                    "runAttempt",
                    "jobId",
                    "headSha",
                    "rawPath",
                    "validationStatus",
                    "validationIssues",
                )
            },
        )

    def open_original_log(self, sid):
        """Ask the OS to open the original .txt using its default application."""
        if sid not in self.rows:
            raise ValueError("Muestra fuera del manifiesto activo.")
        row = self.rows[sid]
        # Revalidate the original file, even if the viewer has cached its lines.
        read_log(self.root, row)
        path = (self.root / row["rawPath"]).resolve()
        if path.suffix.lower() != ".txt":
            raise ValueError("Solo se pueden abrir archivos .txt originales.")
        if sys.platform == "win32":
            os.startfile(str(path))
        else:
            opener = "open" if sys.platform == "darwin" else "xdg-open"
            subprocess.Popen(
                [opener, str(path)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL
            )
        return {"requested": True}

    def preprocessing_output(self, sid):
        """The current preprocess.py main, applied to this sample only."""
        self.lines(sid)  # same original-log validation as the viewer
        row = self.rows[sid]
        path = (self.root / row["rawPath"]).resolve()
        raw = path.read_bytes()
        if digest(raw) != row.get("sha256"):
            raise ValueError("SHA-256 del log no coincide con el manifiesto.")
        # Keep LF-delimited original line numbers, including bare carriage returns.
        log = raw.decode("utf-8")
        try:
            from preprocess import preprocess_log, compression_metrics
            from transformers import AutoTokenizer

            if self._preprocess_tokenizer is None:
                model_path = Path(os.environ["MODELS_DIR"]).expanduser() / "Qwen/Qwen3-1.7B"
                self._preprocess_tokenizer = AutoTokenizer.from_pretrained(
                    model_path, local_files_only=True, use_fast=True
                )
            tokenizer = self._preprocess_tokenizer
            output = io.StringIO()
            with redirect_stdout(output):
                print(f" \n \n{path= }")
                pp_log = preprocess_log(log, tokenizer)
                print(pp_log)
                metrics = compression_metrics(log, pp_log, tokenizer, max_tokens=4096)
                print(json.dumps(metrics, indent=4))
            return {"output": output.getvalue()}
        except Exception as exc:
            # This optional panel must not prevent manual annotation.
            raise ValueError(f"Preprocesador: {type(exc).__name__}: {exc}") from exc

    def page(self, sid, start, size=PAGE_SIZE):
        lines = self.lines(sid)
        start = min(max(1, start), len(lines))
        end = min(start + min(max(1, size), PAGE_SIZE) - 1, len(lines))
        return dict(
            start=start,
            end=end,
            total=len(lines),
            lines=[[i, lines[i - 1]] for i in range(start, end + 1)],
        )

    def search(self, sid, query, start, direction):
        lines = self.lines(sid)
        query = query.casefold()
        if not query or len(query) > 2000:
            raise ValueError("Introduce un texto de búsqueda de 1–2000 caracteres.")
        start = min(max(1, start), len(lines))
        indices = range(start - 1, len(lines)) if direction == "next" else range(start - 1, -1, -1)
        for i in indices:
            if query in lines[i].casefold():
                return {"hit": i + 1}
        return {"hit": None}

    def save(self, sid, annotation, revision, reject=False):
        if sid not in self.rows:
            raise ValueError("Muestra fuera del manifiesto activo.")
        if type(reject) is not bool:
            raise ValueError("reject debe ser booleano.")
        old, current, locked = self.existing(sid)
        if old is None or locked or revision != current:
            raise ValueError("Registro protegido, ausente o modificado; recarga la muestra.")
        checked = read_log(self.root, self.rows[sid])
        original = self.original(sid, old)
        if original is None:
            raise ValueError("No hay copia original del profesor.")
        if reject:
            # Rejection excludes the sample; do not save unvalidated form edits.
            annotation = original["annotation"]
            state = "rejected"
        else:
            validate_annotation(annotation, len(checked), self.metadata(sid))
            state = "verified" if annotation == original["annotation"] else "corrected"
        backup = record_path(self.backup_dir, sid)
        if not backup.exists():
            atomic_save(backup, original)
        path = self.records.get(sid, record_path(self.output, sid))
        # Preserve the teacher's provenance and creation time; no schema extension.
        record = dict(old, annotation=annotation, reviewStatus=state)
        if digest(path.read_bytes()) != revision:
            raise ValueError("El archivo cambió durante la revisión; recarga la muestra.")
        atomic_save(path, record, replace=True)
        self.records[sid] = path
        return {"record": record, "original": original, "revision": digest(path.read_bytes())}


HTML = r"""<!doctype html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>CI Triage · Label verification</title>
<style>
:root{color-scheme:light;--bg:#f4f6f9;--panel:#fff;--line:#dce2e9;--ink:#17243a;--muted:#627185;--accent:#245b88;--select:#e2eef9;--danger:#a12b32}*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px system-ui,sans-serif}header{background:#17243a;color:white;padding:13px 20px;display:flex;align-items:center;gap:14px;flex-wrap:wrap}header h1{font-size:18px;margin:0}header .right{margin-left:auto}#datasetScope{font-weight:700;color:#d7e8f8;border:1px solid #72869b;padding:4px 10px;border-radius:4px}progress{width:125px;accent-color:#7bb4e1}main{display:grid;grid-template-columns:minmax(0,1.9fr) minmax(330px,1fr);gap:12px;padding:12px;min-height:calc(100vh - 60px)}.panel{background:var(--panel);border:1px solid var(--line);border-radius:8px;min-width:0;padding:14px}h2{font-size:15px;margin:0 0 10px}h3{font-size:13px;margin:14px 0 6px}.row{display:flex;gap:7px;align-items:center;flex-wrap:wrap}.grow{flex:1;min-width:90px}label{font-size:12px;font-weight:650;display:block;margin:10px 0 5px}input,select,textarea,button{font:inherit;border:1px solid #c8d1dc;border-radius:5px;padding:7px 9px;background:white;color:var(--ink)}input,textarea,select{min-width:0;max-width:100%}button{cursor:pointer;font-weight:600}button:hover{background:#ecf2f8}button:disabled{opacity:.5;cursor:default}.primary{background:var(--accent);border-color:var(--accent);color:white}.primary:hover{background:#184668}.muted{color:var(--muted);font-size:12px}.error{color:var(--danger);font-weight:600}.success{color:#17643e;font-weight:600}#sampleInfo{padding:10px 0;overflow-wrap:anywhere}#scenario{font-size:12px;color:#40566c;background:#eef3f8;border:1px solid #d6e0ea;padding:9px;border-radius:5px;margin:8px 0}#viewer{height:clamp(300px,65vh,820px);overflow:auto;border:1px solid var(--line);margin:8px 0;border-radius:5px;background:#fbfcfe;font:12px/1.5 ui-monospace,SFMono-Regular,Consolas,monospace}.logline{display:flex;min-width:100%;width:max-content;border-bottom:1px solid #edf0f4}.logline .num{position:sticky;left:0;min-width:76px;text-align:right;font:inherit;color:#506680;background:#f0f3f7;border:0;border-radius:0;padding:4px 9px;align-self:stretch}.logline .txt{white-space:pre;padding:4px 9px;user-select:text}.logline.selected,.logline.selected .num{background:#dcebf9}.logline.hit{outline:2px solid #b38638;outline-offset:-2px}#evidence{display:flex;flex-wrap:wrap;gap:5px;margin:8px 0}.chip{font:12px ui-monospace,monospace;background:var(--select);border:1px solid #c4d7e9;border-radius:5px;padding:4px 6px;display:flex;gap:4px;align-items:center}.chip button{font:inherit;padding:1px 3px;border:0;background:transparent}.wide{width:100%}textarea{resize:vertical;min-height:92px}details{border-top:1px solid var(--line);margin-top:13px;padding-top:10px}summary{cursor:pointer;font-weight:650}pre{white-space:pre-wrap;overflow-wrap:anywhere;max-height:340px;overflow:auto;background:#f4f6f9;padding:10px;font:12px/1.5 ui-monospace,monospace}.smallinput{width:92px}#status{min-height:20px;margin-top:8px;overflow-wrap:anywhere}#sample{width:100%}#rootCount{float:right}#metadata{margin:8px 0}#guide{font-size:12px;line-height:1.55}.actions{margin-top:14px;display:flex;gap:8px}.actions button{flex:1}#empty{text-align:center;padding:35px;color:var(--muted)}@media(max-width:850px){main{grid-template-columns:1fr}#viewer{height:50vh}}
</style></head><body>
<header><h1>CI Triage / Verificación de etiquetas</h1><span id="datasetScope">DATASET COMPLETO</span><span class="right" id="progressText"></span><progress id="progress" max="1" value="0"></progress></header>
<main><section class="panel"><h2>Muestra y log original</h2>
<div class="row"><select id="repo" class="grow" aria-label="Repositorio"><option value="">Todos los repositorios</option></select><select id="filter" aria-label="Estado"><option value="unreviewed">Pendientes</option><option value="verified">Verificadas</option><option value="corrected">Corregidas</option><option value="rejected">Rechazadas</option><option value="all">Todas</option></select></div>
<label for="runQuery">Buscar muestra por Run ID</label>
<div class="row"><input id="runQuery" class="grow" type="text" inputmode="numeric" placeholder="Ej. 46861275204" aria-label="Run ID"><button id="findRun">Buscar muestra</button><button id="clearRun">Limpiar</button></div>
<div id="runStatus" class="muted" role="status" aria-live="polite"></div>
<label for="sample">Seleccionar muestra</label><select id="sample"></select>
<div class="row" style="margin-top:7px"><button id="prevSample">← Anterior</button><button id="nextSample">Siguiente →</button><span id="sampleIndex" class="muted"></span></div>
<div id="sampleInfo" class="muted"></div>
<div class="row"><input id="query" class="grow" placeholder="Buscar texto en todo el log" aria-label="Buscar texto"><button id="findPrev">↑</button><button id="findNext">Buscar ↓</button><button id="clearSearch">Limpiar</button></div>
<div class="row" style="margin-top:7px"><button id="firstPage">Inicio</button><button id="prevPage">−200</button><button id="nextPage">+200</button><button id="lastPage">Final</button><input id="lineNumber" type="number" min="1" class="smallinput" placeholder="Línea" aria-label="Número de línea"><button id="jump">Ir</button><span id="pageInfo" class="muted"></span><button id="openOriginal" disabled>Abrir log original</button></div>
<div id="viewer" tabindex="0" aria-label="Log original"><div id="empty">Selecciona una muestra.</div></div><div class="muted">Pulsa el número de una línea para añadirla o quitarla como evidencia. La búsqueda es literal, sin distinguir mayúsculas. No se aplica el preprocesador.</div>
</section><aside class="panel"><h2>Revisión de FailureAnnotation</h2><div id="scenario"></div><p id="provenance" class="muted"></p><details><summary>Etiqueta original del profesor</summary><pre id="original"></pre><button id="restore">Restaurar propuesta original</button></details>
<label for="cause">Cause · causa primaria</label><select id="cause" class="wide"><option value="">Seleccionar…</option><option>flaky</option><option>lint</option><option>type</option><option>test</option><option>build</option><option>infra</option><option>unknown</option></select>
<div id="causeHint" class="muted" style="margin-top:5px"></div>
<label for="action">Action · acción propuesta</label><select id="action" class="wide"><option value="">Seleccionar…</option><option>retry</option><option>local-fix</option><option>escalate</option><option>needs-human</option></select>
<label for="root">Root cause (en inglés) <span class="muted" id="rootCount">0/500</span></label><textarea id="root" class="wide" maxlength="500" placeholder="Descripción específica; dejar vacío para null"></textarea>
<label>Evidence lines · <span id="evidenceCount">0/20</span></label><div id="evidence"></div><div class="row"><input id="manualLines" class="grow" placeholder="Ej. 15, 23, 45-48" aria-label="Añadir líneas"><button id="addLines">Añadir</button><button id="clearEvidence">Vaciar</button></div>
<div class="actions"><button class="primary" id="save">Guardar revisión</button><button class="primary" id="saveNext">Guardar y siguiente</button></div><div class="actions"><button id="reject" style="color:var(--danger)">Rechazar y siguiente</button></div><div id="status" role="status" aria-live="polite"></div>
<details open><summary>Metadatos del job y contexto</summary><div id="metadata"></div></details><details><summary>Historial retrospectivo y check annotations</summary><p class="muted">Para determinar cause; no usar resultados posteriores para justificar action. No confundir GitHub retries con previousAttempts de ci-triage.</p><pre id="retro"></pre></details>
<details id="preprocessPanel"><summary>Salida del preprocesador</summary><p class="muted">Salida de preprocess.py para localizar evidencias. No uses estas muestras para ajustar el sistema antes de congelar la evaluación. Contrasta los números y el contenido con el log original.</p><pre id="preprocessOutput"></pre></details>
<details><summary>Guía rápida</summary><div id="guide"><p><b>flaky:</b> inestabilidad demostrada del mecanismo de test, no cualquier fallo intermitente. <b>lint:</b> reglas de estilo/lint. <b>type:</b> violación estática del sistema de tipos. <b>test:</b> defecto funcional de producción o del test. <b>build:</b> dependencias, sintaxis, compilación no tipológica, configuración. <b>infra:</b> entorno externo. <b>unknown:</b> evidencia insuficiente o categoría no identificable.</p><p><b>retry:</b> solo flaky/infra cuando el reintento esté justificado por la evidencia al momento del fallo. <b>local-fix:</b> lint cuando la corrección local sea apropiada. <b>escalate:</b> por defecto ante incertidumbre. <b>needs-human:</b> intervención o autorización humana imprescindible demostrada.</p><p>Elige evidencia sustantiva, no solo el código de salida. Los índices son del log, no del código fuente. No inventes mecanismos causales. Si solo los metadatos sustentan la causa, puede usarse [].</p></div></details>
</aside></main>
<script>
'use strict';
const $=id=>document.getElementById(id); const token=location.pathname.split('/')[1];
let samples=[], current=null, evidence=new Set(), pageStart=1, pageEnd=0, hit=null, dirty=false, busy=false, queryUsed='', searchAnchor=null, lastFilter='unreviewed', lastRepo='';
let preprocessingSample=null, activeRun='';
function resetPreprocessing(){preprocessingSample=null;$('preprocessPanel').open=false;$('preprocessOutput').textContent='';}
$('preprocessPanel').ontoggle=async()=>{
    const sample=current;
    if(!$('preprocessPanel').open||!sample||preprocessingSample===sample)return;
    preprocessingSample=sample;
    $('preprocessOutput').textContent='Calculando salida del preprocesador…';
    try{
        const result=await api('preprocess',{id:sample.id});
        if(current===sample)$('preprocessOutput').textContent=result.output;
    }catch(e){
        if(current===sample){preprocessingSample=null;$('preprocessOutput').textContent=e.message;}
    }
};
const hints={flaky:'Inestabilidad demostrada del mecanismo de pruebas.',lint:'Incumplimiento de reglas de lint o formato.',type:'Violación estática del sistema de tipos.',test:'Defecto funcional de código o test.',build:'Dependencias, sintaxis, compilación, configuración.',infra:'Fallo atribuible al entorno externo.',unknown:'Causa no suficientemente establecida.'};
function status(s,kind='muted'){$('status').textContent=s;$('status').className=kind;}
async function api(route,params={},body){const u='/'+token+'/api/'+route+'?'+new URLSearchParams(params);const res=await fetch(u,{method:body===undefined?'GET':'POST',headers:{'Content-Type':'application/json'},body:body===undefined?undefined:JSON.stringify(body)});const obj=await res.json();if(!res.ok)throw Error(obj.error||'Error del servidor');return obj;}
async function run(fn){if(busy)return;busy=true;updateButtons();try{await fn();}catch(e){status(e.message,'error');}finally{busy=false;updateButtons();}}
function node(tag,text){const el=document.createElement(tag);if(text!==undefined)el.textContent=text;return el;}
function filtered(){return samples.filter(s=>(!activeRun||s.runId===activeRun)&&(!$('repo').value||s.repo===$('repo').value)&&($('filter').value==='all'||s.state===$('filter').value));}
const stateNames={unreviewed:'Pendiente',verified:'Verificada',corrected:'Corregida',rejected:'Rechazada'};
function renderList(){const list=filtered();$('sample').replaceChildren();if(!list.length){const o=node('option','No hay muestras en este filtro');o.value='';$('sample').append(o);}for(const s of list){const o=node('option',`${stateNames[s.state]} · ${s.repo} · ${s.job||''} · ${s.id.split(':').slice(1).join(':')}`);o.value=s.id;$('sample').append(o);}if(current&&list.some(s=>s.id===current.id))$('sample').value=current.id;else $('sample').selectedIndex=-1;const verified=samples.filter(s=>s.state==='verified').length,corrected=samples.filter(s=>s.state==='corrected').length,rejected=samples.filter(s=>s.state==='rejected').length;$('progress').max=Math.max(1,samples.length);$('progress').value=verified+corrected+rejected;$('progressText').textContent=`${verified+corrected}/${samples.length} aceptadas · ${verified} verificadas · ${corrected} corregidas · ${rejected} rechazadas`;updateButtons();}
function updateButtons(){const list=filtered(), idx=current?list.findIndex(s=>s.id===current.id):-1;$('sampleIndex').textContent=idx>=0?`${idx+1}/${list.length}`:`${list.length} muestras`;for(const id of ['save','saveNext','reject','addLines','clearEvidence'])$(id).disabled=busy||!current||current.locked;$('restore').disabled=busy||!current||current.locked||!current.original;for(const id of ['cause','action','root','manualLines'])$(id).disabled=busy||!current||current.locked;for(const id of ['sample','repo','filter','runQuery','findRun','clearRun'])$(id).disabled=busy;$('prevSample').disabled=busy||idx<=0;$('nextSample').disabled=busy||!list.length||idx===list.length-1;for(const id of ['firstPage','prevPage','nextPage','lastPage','jump','findPrev','findNext','clearSearch','openOriginal'])$(id).disabled=busy||!current;}
function guard(){return !dirty||confirm('Hay cambios sin guardar. ¿Descartarlos?');}
function markDirty(){dirty=true;}
function updatePolicy(){if(!current)return;const c=$('cause').value;for(const o of $('action').options){o.disabled=(o.value==='retry'&&!['flaky','infra'].includes(c))||(o.value==='local-fix'&&c!=='lint');}if($('action').selectedOptions[0]?.disabled)$('action').value='';$('causeHint').textContent=hints[c]||'';}
function showEvidence(){const el=$('evidence');el.replaceChildren();for(const n of [...evidence].sort((a,b)=>a-b)){const chip=node('span');chip.className='chip';const jump=node('button',String(n));jump.title='Ir a evidencia';jump.onclick=()=>run(()=>go(n));const rm=node('button','×');rm.title='Quitar evidencia';rm.disabled=current?.locked;rm.onclick=()=>toggle(n);chip.append(jump,rm);el.append(chip);}$('evidenceCount').textContent=`${evidence.size}/20`;for(const row of $('viewer').querySelectorAll('.logline')){const selected=evidence.has(Number(row.dataset.line));row.classList.toggle('selected',selected);row.querySelector('button').setAttribute('aria-pressed',String(selected));}}
function toggle(n){if(busy||!current||current.locked)return;if(evidence.has(n))evidence.delete(n);else if(evidence.size<20)evidence.add(n);else {status('Máximo de 20 evidencias.','error');return;}markDirty();showEvidence();}
async function showPage(start,focus=null){const p=await api('page',{id:current.id,start});pageStart=p.start;pageEnd=p.end;$('pageInfo').textContent=`${p.start}–${p.end} de ${p.total.toLocaleString('es')}`;const v=$('viewer');v.replaceChildren();const fragment=document.createDocumentFragment();for(const [n,text] of p.lines){const row=node('div');row.className='logline';row.dataset.line=n;if(n===hit)row.classList.add('hit');const b=node('button',String(n));b.className='num';b.title='Seleccionar línea '+n;b.onclick=()=>toggle(n);b.disabled=current.locked;const t=node('span',text);t.className='txt';row.append(b,t);fragment.append(row);}v.append(fragment);v.scrollTop=0;showEvidence();if(focus){const target=v.querySelector(`[data-line="${focus}"]`);if(target){v.scrollTop=target.offsetTop-v.offsetTop;target.scrollIntoView({block:'center',inline:'nearest'});}}}
async function go(n){if(!Number.isSafeInteger(n)||n<1||n>current.total)throw Error('Número de línea fuera del log.');await showPage(Math.floor((n-1)/200)*200+1,n);$('lineNumber').value=n;}
async function openSample(id,force=false){if(!id||(!force&&!guard())){renderList();return;}const s=await api('sample',{id});current=s;resetPreprocessing();dirty=false;evidence=new Set(Array.isArray(s.record.annotation.evidenceLines)?s.record.annotation.evidenceLines.filter(n=>Number.isSafeInteger(n)&&n>=1&&n<=s.total):[]);hit=null;searchAnchor=null;queryUsed='';$('query').value='';$('cause').value=s.record?.annotation.cause||'';$('action').value=s.record?.annotation.action||'';$('root').value=s.record?.annotation.rootCause||'';$('rootCount').textContent=`${$('root').value.length}/500`;$('manualLines').value='';$('lineNumber').value='';$('sampleInfo').textContent=`${s.info.repo} · ${s.info.workflowName||''} · ${s.info.jobName||''} | run ${s.info.runId} / attempt ${s.info.runAttempt} / job ${s.info.jobId} | ${s.info.validationStatus}`;renderProvenance();const m=s.metadata;$('scenario').textContent='Acciones disponibles según cause: retry para flaky/infra; local-fix para lint.'+(m.logIntegrity?.possibleTruncation?' Atención: log posiblemente truncado.':'');const {githubRetryHistory,checkAnnotations,checkAnnotationCoverage,attemptConclusion,...direct}=m;const details=node('pre',JSON.stringify({ ...s.info,...direct},null,2));$('metadata').replaceChildren(details);$('retro').textContent=JSON.stringify({githubRetryHistory,checkAnnotations,checkAnnotationCoverage,attemptConclusion},null,2);updatePolicy();renderList();const first=[...evidence].sort((a,b)=>a-b)[0];if(first)await go(first);else await showPage(1);status(s.locked?'Revisión previa sin copia original: solo lectura.':s.record.reviewStatus==='unreviewed'?'Revisa la propuesta del profesor y guarda o rechaza.':'Revisión guardada: '+stateNames[s.record.reviewStatus]);}
async function search(direction){const q=$('query').value.trim();if(!q)throw Error('Introduce un texto de búsqueda.');if(q!==queryUsed){searchAnchor=null;queryUsed=q;}const start=searchAnchor===null?(direction==='next'?pageStart:pageEnd):searchAnchor+(direction==='next'?1:-1);if(start<1||start>current.total){status('No hay más coincidencias en esa dirección.');return;}const r=await api('search',{id:current.id,q,start,direction});if(r.hit===null){status('No hay más coincidencias en esa dirección.');return;}hit=r.hit;searchAnchor=r.hit;await go(hit);status('Coincidencia en línea '+hit);}
function addLines(){const text=$('manualLines').value.trim();if(!text)return;const next=new Set(evidence);for(const piece of text.split(/[\s,;]+/)){if(!piece)continue;const m=piece.match(/^(\d+)(?:-(\d+))?$/);if(!m)throw Error('Formato inválido: usa números o rangos 15-18.');const a=Number(m[1]),b=Number(m[2]||m[1]);if(!Number.isSafeInteger(a)||!Number.isSafeInteger(b)||a<1||b<a||b>current.total||b-a>19)throw Error('Rango de evidencias inválido (máximo 20 líneas).');for(let i=a;i<=b;i++)next.add(i);if(next.size>20)throw Error('Máximo de 20 evidencias.');}evidence=next;$('manualLines').value='';markDirty();showEvidence();}
function renderProvenance(){const r=current.record;$('provenance').textContent=`${stateNames[r.reviewStatus]} · Modelo: ${r.modelName} · Prompt: ${r.promptVersion??'desconocido'} · ${r.createdAt??''}`;$('original').textContent=current.original?JSON.stringify(current.original.annotation,null,2):'No se conserva una copia anterior a la revisión.';}
function annotationFromForm(){return {cause:$('cause').value,action:$('action').value,rootCause:$('root').value.trim()||null,evidenceLines:[...evidence].sort((a,b)=>a-b)};}
function restore(){if(!current?.original||current.locked)return;const a=current.original.annotation;$('cause').value=a.cause||'';$('action').value=a.action||'';$('root').value=a.rootCause||'';$('rootCount').textContent=`${$('root').value.length}/500`;evidence=new Set(Array.isArray(a.evidenceLines)?a.evidenceLines.filter(n=>Number.isSafeInteger(n)&&n>=1&&n<=current.total):[]);updatePolicy();markDirty();showEvidence();}
async function save(next,reject=false){if(!current||current.locked)return;const annotation=annotationFromForm();if(!reject&&(!annotation.cause||!annotation.action))throw Error('Selecciona cause y action.');if(reject&&!confirm('¿Rechazar esta muestra? Se conserva la propuesta original y se descartan las modificaciones del formulario.'))return;const oldList=filtered(),index=oldList.findIndex(s=>s.id===current.id);const r=await api('save',{},{id:current.id,annotation,revision:current.revision,reject});current.record=r.record;current.original=r.original;current.revision=r.revision;dirty=false;samples.find(s=>s.id===current.id).state=r.record.reviewStatus;renderProvenance();if(reject){restore();dirty=false;}renderList();status('Revisión guardada: '+stateNames[r.record.reviewStatus],'success');if(next){const candidates=filtered().filter(s=>s.id!==current.id&&s.state==='unreviewed');const nextId=oldList.slice(index+1).find(s=>candidates.some(c=>c.id===s.id))?.id||candidates[0]?.id;if(nextId)await openSample(nextId,true);else status('Revisión guardada. No quedan muestras pendientes en este filtro.','success');}}
async function refilter(){if(!guard()){$('filter').value=lastFilter;$('repo').value=lastRepo;renderList();return;}lastFilter=$('filter').value;lastRepo=$('repo').value;const list=filtered();renderList();if(list.length)await openSample(list[0].id,true);else {current=null;resetPreprocessing();dirty=false;evidence.clear();$('viewer').replaceChildren(node('p','No hay muestras en este filtro.'));for(const id of ['sampleInfo','scenario','pageInfo','retro','causeHint','original','provenance'])$(id).textContent='';$('metadata').replaceChildren();for(const id of ['cause','action','root','manualLines','lineNumber'])$(id).value='';$('rootCount').textContent='0/500';showEvidence();status('No hay muestras en este filtro.');}}
async function findRun(){
    const q=$('runQuery').value.trim();
    const message=$('runStatus');
    if(!/^\d+$/.test(q)){
        message.textContent='Introduce un Run ID numérico completo.';
        return;
    }
    const matches=samples.filter(s=>s.runId===q);
    if(!matches.length){
        message.textContent='No hay anotaciones de IA disponibles para ese Run ID. Se mantiene la selección actual.';
        return;
    }
    if(!guard())return;
    // Search all reviewable samples, including those outside the current filters.
    activeRun=q;
    $('repo').value=lastRepo='';
    $('filter').value=lastFilter='all';
    message.textContent=`${matches.length} coincidencia(s) para Run ID ${q}.`;
    renderList();
    await openSample(matches[0].id,true);
}
function clearRun(){
    activeRun='';
    $('runQuery').value='';
    $('runStatus').textContent='';
    // Clearing the search never discards edits or changes the open sample.
    renderList();
}
$('findRun').onclick=()=>run(findRun);
$('runQuery').onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();$('findRun').click();}};
$('clearRun').onclick=()=>run(clearRun);
$('sample').onchange=()=>run(()=>openSample($('sample').value));$('repo').onchange=()=>run(refilter);$('filter').onchange=()=>run(refilter);
$('prevSample').onclick=()=>run(()=>{const l=filtered(),i=l.findIndex(s=>s.id===current?.id);return openSample(l[i-1]?.id);});$('nextSample').onclick=()=>run(()=>{const l=filtered(),i=l.findIndex(s=>s.id===current?.id);return openSample(l[i+1]?.id);});
$('firstPage').onclick=()=>run(()=>showPage(1));$('prevPage').onclick=()=>run(()=>showPage(Math.max(1,pageStart-200)));$('nextPage').onclick=()=>run(()=>showPage(Math.min(Math.floor((current.total-1)/200)*200+1,pageStart+200)));$('lastPage').onclick=()=>run(()=>go(current.total));$('jump').onclick=()=>run(()=>go(Number($('lineNumber').value)));$('lineNumber').onkeydown=e=>{if(e.key==='Enter')$('jump').click();};
$('openOriginal').onclick=()=>run(async()=>{if(!current)return;await api('open-log',{},{id:current.id});status('Solicitud de apertura del log original enviada.');});
$('findPrev').onclick=()=>run(()=>search('prev'));$('findNext').onclick=()=>run(()=>search('next'));$('query').onkeydown=e=>{if(e.key==='Enter')$('findNext').click();};$('clearSearch').onclick=()=>run(async()=>{$('query').value='';hit=null;searchAnchor=null;queryUsed='';await showPage(pageStart);});
$('cause').onchange=()=>{markDirty();updatePolicy();};$('action').onchange=markDirty;$('root').oninput=()=>{markDirty();$('rootCount').textContent=`${$('root').value.length}/500`;};$('addLines').onclick=()=>run(addLines);$('manualLines').onkeydown=e=>{if(e.key==='Enter')$('addLines').click();};$('clearEvidence').onclick=()=>{evidence.clear();markDirty();showEvidence();};$('save').onclick=()=>run(()=>save(false));$('saveNext').onclick=()=>run(()=>save(true));$('reject').onclick=()=>run(()=>save(true,true));$('restore').onclick=()=>run(restore);
window.addEventListener('beforeunload',e=>{if(dirty){e.preventDefault();e.returnValue='';}});document.addEventListener('keydown',e=>{if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='s'){e.preventDefault();if(!$('save').disabled)$('save').click();}});
run(async()=>{const info=await api('init');samples=info.samples;for(const repo of [...new Set(samples.map(s=>s.repo))].sort()){const o=node('option',repo);o.value=repo;$('repo').append(o);}renderList();const first=filtered()[0]||samples[0];if(first){if(first.state!=='unreviewed'){$('filter').value='all';lastFilter='all';}await openSample(first.id,true);}else status('No hay etiquetas de IA disponibles para revisión.');});
</script></body></html>"""


def handler_factory(dataset, token):
    prefix = "/" + token

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass  # do not log raw sample IDs or capability token

        def send_data(self, code, data, content_type="application/json; charset=utf-8"):
            if isinstance(data, dict):
                data = json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
            elif isinstance(data, str):
                data = data.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'",
            )
            self.end_headers()
            self.wfile.write(data)

        def dispatch(self, post=False):
            try:
                expected_host = f"127.0.0.1:{self.server.server_port}"
                if self.headers.get("Host") != expected_host:
                    self.send_data(403, {"error": "Local host required"})
                    return
                url = urlsplit(self.path)
                if not post and url.path == prefix + "/":
                    self.send_data(200, HTML, "text/html; charset=utf-8")
                    return
                if not url.path.startswith(prefix + "/api/"):
                    self.send_data(404, {"error": "Not found"})
                    return
                route = url.path.removeprefix(prefix + "/api/")
                q = parse_qs(url.query)

                def param(k, default=""):
                    return q.get(k, [default])[0]

                if post:
                    if (
                        route not in ("save", "open-log")
                        or self.headers.get("Origin") != "http://" + expected_host
                        or self.headers.get_content_type() != "application/json"
                    ):
                        self.send_data(403, {"error": "Same-origin JSON required"})
                        return
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= 16384:
                        raise ValueError("Invalid request size")
                    data = json.loads(self.rfile.read(size))
                    if route == "open-log":
                        if (
                            not isinstance(data, dict)
                            or set(data) != {"id"}
                            or not isinstance(data["id"], str)
                        ):
                            raise ValueError("Invalid open-log request")
                        result = dataset.open_original_log(data["id"])
                    else:
                        if not isinstance(data, dict) or set(data) != {
                            "id",
                            "annotation",
                            "revision",
                            "reject",
                        }:
                            raise ValueError("Invalid save request")
                        result = dataset.save(
                            data["id"], data["annotation"], data["revision"], data["reject"]
                        )
                elif route == "init":
                    result = {"samples": dataset.listing()}
                elif route == "sample":
                    result = dataset.sample(param("id"))
                elif route == "preprocess":
                    result = dataset.preprocessing_output(param("id"))
                elif route == "page":
                    result = dataset.page(param("id"), int(param("start", "1")))
                elif route == "search":
                    direction = param("direction", "next")
                    if direction not in ("next", "prev"):
                        raise ValueError("Invalid search direction")
                    result = dataset.search(
                        param("id"), param("q"), int(param("start", "1")), direction
                    )
                else:
                    self.send_data(404, {"error": "Not found"})
                    return
                self.send_data(200, result)
            except (OSError, ValueError, TypeError, KeyError) as e:
                self.send_data(400, {"error": str(e)})

        def do_GET(self):
            self.dispatch()

        def do_POST(self):
            self.dispatch(post=True)

    return Handler


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--datasets-dir", type=Path, default=os.environ.get("DATASETS_DIR"))
    p.add_argument("--audit-dir", type=Path, help="Default: $DATASETS_DIR/raw_gh_logs/audit")
    p.add_argument("--output-dir", type=Path, help="Default: $DATASETS_DIR/raw_gh_logs/annotations")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--include-suspect", action="store_true")
    p.add_argument("--port", type=int, default=8766)
    p.add_argument("--no-browser", action="store_true")
    args = p.parse_args(argv)
    if args.datasets_dir is None:
        p.error("Set DATASETS_DIR or --datasets-dir")
    try:
        root = Path(args.datasets_dir).expanduser().resolve()
        raw = (root / "raw_gh_logs").resolve()
        reserved = raw / "annotations"
        audit_dir = (args.audit_dir or raw / "audit").expanduser().resolve()
        output = (args.output_dir or reserved).expanduser().resolve()
        if output.is_relative_to(raw) and not output.is_relative_to(reserved):
            raise ValueError("Inside raw_gh_logs, output must be under annotations/")
        dataset = Dataset(root, audit_dir, output, args.seed, args.include_suspect)
        token = secrets.token_urlsafe(24)
        with HTTPServer(("127.0.0.1", args.port), handler_factory(dataset, token)) as server:
            url = f"http://127.0.0.1:{server.server_port}/{token}/"
            print(
                f"Dataset completo | {len(dataset.listing())} anotaciones de IA | salida: {output}\n{url}\nCtrl+C para cerrar.",
                flush=True,
            )
            if not args.no_browser:
                webbrowser.open(url)
            server.serve_forever()
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError, KeyError, TypeError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
