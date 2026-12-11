"""Local Qwen3 diagnostic baseline with constrained JSON generation."""

import json
import logging
from collections.abc import Sequence
from threading import Lock
from typing import override

from pydantic import ValidationError

from ..contracts import Cause
from ..models import CompressedLog, Diagnosis, LogLine
from ..paths import MODELS_DIR
from ..protocols import Classifier
from .qwen_prompt import prompt_tokens, render_lines

LOGGER = logging.getLogger(__name__)

DEFAULT_MODEL = "ggml-org/Qwen3-1.7B-GGUF/Qwen3-1.7B-Q4_K_M.gguf"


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
        predict_confidence: bool = True,
    ) -> None:
        from llama_cpp import Llama, LlamaGrammar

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
        self.predict_confidence = predict_confidence

        schema = Diagnosis.model_json_schema()
        if not self.predict_confidence:
            schema["properties"].pop("confidence")
        schema["required"] = list(schema["properties"])
        schema["additionalProperties"] = False
        self.grammar = LlamaGrammar.from_json_schema(json.dumps(schema), verbose=False)

    @override
    def classify(self, log: CompressedLog) -> Diagnosis:
        return self.diagnose(log.text)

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

            result = self.model.create_completion(
                prompt=tokens,
                max_tokens=self.max_tokens,
                temperature=0.0,
                grammar=self.grammar,
                stop=["<|im_end|>"],
                stream=False,
            )

        try:
            raw = result["choices"][0]["text"]
            if self.predict_confidence:
                diagnosis = Diagnosis.model_validate_json(raw)
            else:
                payload = json.loads(raw)
                if not isinstance(payload, dict) or "confidence" in payload:
                    return self._unknown()
                # Placeholder only: not a calibrated probability or retry authorization.
                diagnosis = Diagnosis.model_validate({**payload, "confidence": 0.0})
        except (ValidationError, json.JSONDecodeError):
            LOGGER.warning("Model returned an invalid diagnosis")
            return self._unknown()

        if not set(diagnosis.evidence_lines).issubset(valid_numbers):
            LOGGER.warning("Model cited lines absent from the compressed log")
            return self._unknown()
        if diagnosis.cause != Cause.UNKNOWN and not diagnosis.evidence_lines:
            LOGGER.warning("Model returned a diagnosis without evidence")
            return self._unknown()

        return diagnosis

    def _prompt_tokens(self, text: str) -> list[int]:
        return prompt_tokens(self.model, text, predict_confidence=self.predict_confidence)

    @staticmethod
    def _unknown() -> Diagnosis:
        return Diagnosis(cause=Cause.UNKNOWN, confidence=0.0)
