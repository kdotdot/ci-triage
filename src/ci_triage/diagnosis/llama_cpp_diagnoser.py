"""Local Qwen3 diagnostic baseline with constrained JSON generation."""

import json
import logging
from collections.abc import Sequence
from copy import deepcopy
from threading import Lock
from typing import override

from pydantic import ValidationError

from ..contracts import Action, Cause
from ..models import CompressedLog, Diagnosis, LogLine
from ..paths import MODELS_DIR
from ..protocols import Classifier
from .qwen_prompt import PromptTokenizer, prompt_parts, render_lines

LOGGER = logging.getLogger(__name__)

DEFAULT_MODEL = "models-v1.0.0/Qwen3-0.6b-base-Q4_K_M.gguf"

# Generation limits only: the public Diagnosis contract remains unchanged.
MAX_GENERATED_EVIDENCE = 20
MAX_ROOT_CAUSE_CHARS = 120


class LlamaCppDiagnoser(Classifier):
    """Classify selected log lines with a locally loaded Qwen3 GGUF."""

    def __init__(
        self,
        model_name: str = DEFAULT_MODEL,
        *,
        n_ctx: int = 4096,
        max_tokens: int = 192,
        n_gpu_layers: int = 0,
        n_threads: int | None = None,
    ) -> None:
        from llama_cpp import Llama

        if not 0 < max_tokens < n_ctx:
            raise ValueError("Require 0 < max_tokens < n_ctx")

        self.model = Llama(
            model_path=str(MODELS_DIR / model_name),
            n_ctx=n_ctx,
            n_gpu_layers=n_gpu_layers,
            n_threads=n_threads,
            verbose=False,
        )
        self.n_ctx = n_ctx
        self.max_tokens = max_tokens
        self._lock = Lock()

        try:
            schema = Diagnosis.model_json_schema()
            properties = schema["properties"]
            properties.pop("confidence")
            properties["evidence_lines"]["maxItems"] = MAX_GENERATED_EVIDENCE
            properties["root_cause"] = {
                "anyOf": [
                    {"type": "string", "maxLength": MAX_ROOT_CAUSE_CHARS},
                    {"type": "null"},
                ]
            }
            schema["required"] = list(properties)
            schema["additionalProperties"] = False
            self._schema = schema
            self._prefix, self._suffix = prompt_parts(self.model)
        except Exception:
            self.model.close()
            raise

    def compression_settings(self, tokenizer, max_tokens):
        if max_tokens <= 0:
            raise ValueError("Invalid compression budget")
        available = self.n_ctx - self.max_tokens - len(self._prefix) - len(self._suffix)
        if available <= 0:
            raise ValueError("Context cannot hold the instructions and reserved response")
        return PromptTokenizer(self.model), min(max_tokens, available)

    @override
    def classify(self, log: CompressedLog) -> Diagnosis:
        return self.diagnose(log.text)

    def _grammar_for(self, valid_numbers: set[int]):
        """Restrict generation to original line numbers visible in this request."""
        from llama_cpp import LlamaGrammar

        schema = deepcopy(self._schema)
        schema["properties"]["evidence_lines"]["items"] = {
            "type": "integer",
            "enum": sorted(valid_numbers),
        }
        return LlamaGrammar.from_json_schema(json.dumps(schema), verbose=False)

    def diagnose(self, lines: Sequence[LogLine]) -> Diagnosis:
        if not lines:
            return self._unknown()

        # Numbered original lines are the only input from the dataset.
        text = render_lines(lines)
        valid_numbers = {line.line_number for line in lines}

        with self._lock:
            tokens = self._prompt_tokens(text)
            if len(tokens) + self.max_tokens > self.n_ctx:
                LOGGER.warning("Diagnostic prompt exceeds context budget")
                return self._unknown()

            # The allowed evidence IDs change with each compressed log.
            grammar = self._grammar_for(valid_numbers)
            result = self.model.create_completion(
                prompt=tokens,
                max_tokens=self.max_tokens,
                temperature=0.0,
                grammar=grammar,
                stop=["<|im_end|>"],
                stream=False,
            )

        try:
            raw = result["choices"][0]["text"]
            payload = json.loads(raw)
            if not isinstance(payload, dict) or "confidence" in payload:
                raise ValueError("Unexpected diagnostic payload")

            # Filter before Pydantic validation so even out-of-range integers
            # (including zero or negative IDs) cannot invalidate valid references.
            cited = payload.get("evidence_lines", [])
            if not isinstance(cited, list) or any(type(n) is not int for n in cited):
                raise ValueError("Evidence must be a list of integer line numbers")
            invalid = sorted(set(cited) - valid_numbers)
            valid = list(dict.fromkeys(n for n in cited if n in valid_numbers))
            if invalid:
                LOGGER.warning("Discarding invalid diagnostic evidence lines: %s", invalid)
            # Keep the first three distinct valid citations in generated order,
            # then return them in original log order.
            payload["evidence_lines"] = sorted(valid[:MAX_GENERATED_EVIDENCE])

            # The grammar should enforce this; validate it defensively as well.
            root_cause = payload.get("root_cause")
            if isinstance(root_cause, str) and len(root_cause) > MAX_ROOT_CAUSE_CHARS:
                raise ValueError("Root cause exceeds generation character limit")

            # PoC constant; confidence estimation is future work.
            diagnosis = Diagnosis.model_validate({**payload, "confidence": 1.0})

            # Preserve the semantic diagnosis, but do not authorize an automatic
            # intervention without evidence. The policy also checks evidence_lines
            # independently of whether proposed_action is enabled.
            if not diagnosis.evidence_lines:
                diagnosis = diagnosis.model_copy(update={"proposed_action": Action.ESCALATE})
        except (ValidationError, ValueError, KeyError, IndexError, TypeError) as exc:
            LOGGER.warning("Model returned an invalid diagnosis (%s)", type(exc).__name__)
            return self._unknown()

        if diagnosis.cause != Cause.UNKNOWN and not diagnosis.evidence_lines:
            LOGGER.warning("Preserving diagnosis without valid evidence; escalation required")

        return diagnosis

    def _prompt_tokens(self, text: str) -> list[int]:
        return self._prefix + self.model.tokenize(text.encode("utf-8"), add_bos=False, special=False) + self._suffix

    @staticmethod
    def _unknown() -> Diagnosis:
        return Diagnosis(cause=Cause.UNKNOWN, confidence=1.0)
