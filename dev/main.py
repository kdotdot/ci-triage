import sys
from pathlib import Path

from ci_triage.compression.compressors.positive_rule_compressor import PositiveRuleCompressor
from ci_triage.contracts import ModelInfo, TriageRequest
from ci_triage.decision.rule_based_policy import RuleBasedDecisionPolicy
from ci_triage.diagnosis.llama_cpp_diagnoser import LlamaCppDiagnoser
from ci_triage.pipeline import TriagePipeline
from ci_triage.tokenizer import LlamaCppTokenizer

# MODEL = "models-v1.0.0/base-Q4_K_M.gguf"
MODEL = "models-v1.0.0/tuned-Q4_K_M.gguf"
MAX_TOKENS = 4096


def main() -> None:
    tokenizer = LlamaCppTokenizer(MODEL)

    pipeline = TriagePipeline(
        tokenizer=tokenizer,
        max_tokens=MAX_TOKENS,
        compressor=PositiveRuleCompressor(),
        classifier=LlamaCppDiagnoser(
            model_name=MODEL,
            n_ctx=4096,
            n_threads=16,
        ),
        policy=RuleBasedDecisionPolicy(),
        model_info=ModelInfo(name="MODEL", version="1"),
    )

    request = TriageRequest.model_validate_json(Path(sys.argv[1]).read_text(encoding="utf-8"))

    result = pipeline.run(request)

    print(result.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
