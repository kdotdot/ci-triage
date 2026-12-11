"""Train a Qwen3 LoRA adapter on frozen TRAIN, with in-memory SFT examples."""

import argparse
import json
import subprocess
import sys
from collections import Counter
from importlib import import_module
from importlib.metadata import version
from pathlib import Path
from statistics import median
from time import perf_counter

from ci_triage.contracts import Cause
from ci_triage.diagnosis.llama_cpp_diagnoser import DEFAULT_MODEL
from ci_triage.diagnosis.qwen_prompt import completion_tokens, compression_settings, prompt_tokens, render_lines
from ci_triage.loader import Dataloader
from ci_triage.models import Diagnosis, Split
from ci_triage.paths import DATASETS_DIR, MODELS_DIR
from ci_triage.tokenizer import LlamaCppTokenizer


def describe(values: list[int]) -> dict:
    if not values:
        return {"count": 0}
    ordered = sorted(values)
    return {
        "count": len(ordered),
        "min": ordered[0],
        "median": median(ordered),
        "p95": ordered[(95 * len(ordered) + 99) // 100 - 1],
        "max": ordered[-1],
    }


class HFTokenBackend:
    """Match the shared llama.cpp prompt builder's tokenization interface."""

    def __init__(self, tokenizer):
        self.tokenizer = tokenizer

    def tokenize(self, text: bytes, *, add_bos: bool, special: bool) -> list[int]:
        if add_bos:
            raise ValueError("Qwen3 prompt builder must not insert BOS")
        return self.tokenizer.encode(
            text.decode("utf-8"),
            add_special_tokens=False,
            split_special_tokens=not special,
        )


def prepare(args: argparse.Namespace, hf_tokenizer=None) -> tuple[list[dict], dict]:
    tokenizer = LlamaCppTokenizer(args.model)
    backend = tokenizer.tokenizer
    hf_backend = HFTokenBackend(hf_tokenizer) if hf_tokenizer is not None else None

    module, name = args.compressor.split(":", 1)
    factory = getattr(import_module(module), name)
    compressor = factory(**json.loads(args.compressor_kwargs))
    loader = Dataloader(args.dataset_dir, assume_first_triage=True)
    log_tokenizer, log_budget = compression_settings(backend, args.n_ctx, args.max_tokens, args.compression_tokens)

    examples, audit = [], []
    counts = Counter()
    causes_before, causes_after = Counter(), Counter()
    prompt_lengths, completion_lengths, sequence_lengths = [], [], []
    total_evidence = retained_evidence = 0

    for request, record in loader.iter_samples(Split.TRAIN):
        annotation = record.annotation
        cause = annotation.cause
        causes_before[cause.value] += 1

        # Must match the input passed to your production compressor.
        compressed = compressor.compress_log(request.log, log_tokenizer, log_budget)
        available = {line.line_number for line in compressed.text}
        original = set(annotation.evidenceLines)
        retained = sorted(original & available)
        total_evidence += len(original)
        retained_evidence += len(retained)

        if not original:
            evidence_status = "not_annotated"
        elif not retained:
            evidence_status = "none"
        elif len(retained) == len(original):
            evidence_status = "full"
        else:
            evidence_status = "partial"
        counts[f"evidence_{evidence_status}"] += 1

        target = {
            "cause": cause.value,
            "evidence_lines": retained,
            "root_cause": annotation.rootCause,
            "proposed_action": annotation.action.value,
        }
        text = render_lines(compressed.text)
        target_json = json.dumps(target, ensure_ascii=False, separators=(",", ":"))
        prompt = prompt_tokens(backend, text)
        completion = completion_tokens(backend, target_json)
        n_prompt, n_completion = len(prompt), len(completion)
        n_total = n_prompt + n_completion
        prompt_lengths.append(n_prompt)
        completion_lengths.append(n_completion)
        sequence_lengths.append(n_total)

        # Collect every exclusion reason, not just the first one.
        reasons = []
        if not compressed.text:
            reasons.append("empty_compressed_log")
        if evidence_status == "none":
            reasons.append("no_retained_evidence")
        if evidence_status == "partial" and not args.allow_partial_evidence:
            reasons.append("partial_evidence_unverified")
        if cause != Cause.UNKNOWN and not retained and not original:
            reasons.append("known_cause_without_annotated_evidence")
        if n_completion > args.max_tokens:
            reasons.append("completion_over_budget")
        if n_prompt + args.max_tokens > args.n_ctx:
            reasons.append("inference_context_over_budget")
        if n_total > args.n_ctx:
            reasons.append("training_context_over_budget")

        # Validate against the same Diagnosis contract without training confidence.
        # Do not silently drop malformed annotation records or contract mismatches.
        if not reasons:
            Diagnosis.model_validate({**target, "confidence": 1.0})

        entry = {
            "sample_id": record.sampleId,
            "cause": cause.value,
            "evidence_status": evidence_status,
            "original_evidence": sorted(original),
            "retained_evidence": retained,
            "prompt_tokens": n_prompt,
            "completion_tokens": n_completion,
            "sequence_tokens": n_total,
            "exclusion_reasons": reasons,
        }
        audit.append(entry)

        if reasons:
            counts.update(reasons)
            continue

        # Compare actual token IDs, including chat delimiters and EOS, not just lengths.
        if hf_backend is not None:
            hf_prompt = prompt_tokens(hf_backend, text)
            hf_completion = completion_tokens(hf_backend, target_json)
            if prompt != hf_prompt or completion != hf_completion:
                raise ValueError(f"HF/GGUF tokenization mismatch: {record.sampleId}")

        # Causal LM shifts labels internally. The entire prompt is masked.
        examples.append(
            {
                "input_ids": prompt + completion,
                "attention_mask": [1] * n_total,
                "labels": [-100] * n_prompt + completion,
            }
        )
        causes_after[cause.value] += 1

    report = {
        "split": Split.TRAIN.value,
        "model": args.model,
        "compressor": args.compressor,
        "compressor_kwargs": json.loads(args.compressor_kwargs),
        "n_ctx": args.n_ctx,
        "max_tokens": args.max_tokens,
        "allow_partial_evidence": args.allow_partial_evidence,
        "confidence_supervised": False,
        "confidence_constant": 1.0,
        "compression_tokens": log_budget,
        "hf_token_ids_verified": hf_backend is not None,
        "samples": len(audit),
        "included": len(examples),
        "excluded": len(audit) - len(examples),
        "counts": dict(counts),
        "causes_before": dict(causes_before),
        "causes_after": dict(causes_after),
        "evidence_retention": retained_evidence / total_evidence if total_evidence else None,
        "tokens_all_samples": {
            "prompt": describe(prompt_lengths),
            "completion": describe(completion_lengths),
            "sequence": describe(sequence_lengths),
        },
        "tokens_included_samples": {
            "sequence": describe([len(row["input_ids"]) for row in examples]),
        },
        "sample_audit": audit,
    }
    return examples, report


# Fixed a priori; EVAL is never used for checkpoint or hyperparameter selection.
SEED = 42
EPOCHS = 3
LORA_RANK = 16
LORA_ALPHA = 32
LORA_DROPOUT = 0.05
LEARNING_RATE = 1e-4
BATCH_SIZE = 1
GRADIENT_ACCUMULATION = 8


def write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def train(args: argparse.Namespace, examples: list[dict], tokenizer) -> None:
    import torch
    from peft import LoraConfig, TaskType, get_peft_model
    from transformers import AutoModelForCausalLM, Trainer, TrainingArguments, set_seed

    if not torch.cuda.is_available() or not torch.cuda.is_bf16_supported():
        raise RuntimeError("CUDA with BF16 support is required for this experiment")
    if torch.cuda.device_count() != 1:
        raise RuntimeError("Use one GPU (set CUDA_VISIBLE_DEVICES if needed)")
    if tokenizer.pad_token_id is None:
        raise ValueError("Expected a pad token in the original Qwen3 tokenizer")

    adapter_dir = args.output_dir / "adapter"
    if adapter_dir.exists():
        raise FileExistsError(f"Adapter already exists: {adapter_dir}; choose a new output directory")

    set_seed(SEED)
    model_path = MODELS_DIR / args.hf_model
    torch.cuda.reset_peak_memory_stats()
    model = AutoModelForCausalLM.from_pretrained(
        str(model_path),
        dtype=torch.bfloat16,
        attn_implementation="sdpa",
        local_files_only=True,
    )
    model.config.use_cache = False
    if any(max(example["input_ids"]) >= model.config.vocab_size for example in examples):
        raise ValueError("An input token ID exceeds the model vocabulary")
    model = get_peft_model(
        model,
        LoraConfig(
            task_type=TaskType.CAUSAL_LM,
            r=LORA_RANK,
            lora_alpha=LORA_ALPHA,
            lora_dropout=LORA_DROPOUT,
            target_modules="all-linear",
            bias="none",
        ),
    )
    model.print_trainable_parameters()

    # Explicit padding preserves the loss mask on prompt and padding positions.
    def collate(batch: list[dict]) -> dict:
        length = max(len(row["input_ids"]) for row in batch)
        pad = {"input_ids": tokenizer.pad_token_id, "attention_mask": 0, "labels": -100}
        return {
            key: torch.tensor([row[key] + [value] * (length - len(row[key])) for row in batch], dtype=torch.long)
            for key, value in pad.items()
        }

    training_args = TrainingArguments(
        output_dir=str(args.output_dir / "trainer"),
        num_train_epochs=EPOCHS,
        per_device_train_batch_size=BATCH_SIZE,
        gradient_accumulation_steps=GRADIENT_ACCUMULATION,
        learning_rate=LEARNING_RATE,
        lr_scheduler_type="linear",
        warmup_steps=0,
        optim="adamw_torch",
        bf16=True,
        activation_checkpointing=True,
        activation_checkpointing_kwargs={"use_reentrant": False},
        logging_steps=1,
        save_strategy="no",
        eval_strategy="no",
        report_to=[],
        remove_unused_columns=False,
        seed=SEED,
        data_seed=SEED,
        use_liger_kernel=True,
    )
    trainer = Trainer(
        model=model,
        args=training_args,
        train_dataset=examples,
        data_collator=collate,
    )
    torch.cuda.synchronize()
    started = perf_counter()
    result = trainer.train()
    torch.cuda.synchronize()
    elapsed = perf_counter() - started

    # Save the final adapter only, not a second copy of the full base model.
    trainer.save_model(str(adapter_dir))
    tokenizer.save_pretrained(str(adapter_dir))
    write_json(
        args.output_dir / "training.json",
        {
            "base_model": str(model_path),
            "samples": len(examples),
            "seed": SEED,
            "epochs": EPOCHS,
            "lora": {"r": LORA_RANK, "alpha": LORA_ALPHA, "dropout": LORA_DROPOUT, "target_modules": "all-linear"},
            "learning_rate": LEARNING_RATE,
            "batch_size": BATCH_SIZE,
            "gradient_accumulation": GRADIENT_ACCUMULATION,
            "precision": "bf16",
            "gpu": torch.cuda.get_device_name(0),
            "gpu_hours_training_wall_time": elapsed / 3600,
            "peak_cuda_allocated_gib": torch.cuda.max_memory_allocated() / 2**30,
            "peak_cuda_reserved_gib": torch.cuda.max_memory_reserved() / 2**30,
            "metrics": result.metrics,
            "versions": {
                name: version(name) for name in ("torch", "transformers", "peft", "accelerate", "llama-cpp-python")
            },
        },
    )
    print(f"Adapter: {adapter_dir}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--analyze-only", action="store_true")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="GGUF tokenizer model")
    parser.add_argument("--hf-model", default="Qwen/Qwen3-1.7B", help="Original HF model directory")
    parser.add_argument("--n-ctx", type=int, default=4096)
    parser.add_argument("--max-tokens", type=int, default=192)
    parser.add_argument(
        "--compressor", default="ci_triage.compression.compressors.positive_rule_compressor:PositiveRuleCompressor"
    )
    parser.add_argument("--compressor-kwargs", default="{}")
    parser.add_argument("--allow-partial-evidence", action="store_true")
    parser.add_argument("--output-dir", type=Path, default=Path("artifacts/sft"))
    parser.add_argument("--dataset-dir", type=Path, default=DATASETS_DIR / "failed_gh_ci")
    parser.add_argument("--compression-tokens", type=int, default=4096)
    parser.add_argument(
        "--llama-cpp-dir", type=Path, help="Checkout with convert_hf_to_gguf.py and build/bin/llama-quantize"
    )
    parser.add_argument("--quantization", choices=("Q4_K_M", "Q5_K_M", "Q8_0"), default="Q4_K_M")
    parser.add_argument("--n-threads", type=int, default=8, help="Shared inference setting for the comparison")
    args = parser.parse_args()
    args.output_dir = args.output_dir.expanduser().resolve()
    if args.llama_cpp_dir is not None:
        args.llama_cpp_dir = args.llama_cpp_dir.expanduser().resolve()
    if args.compression_tokens <= 0 or args.n_threads <= 0:
        parser.error("--compression-tokens and --n-threads must be positive")
    if not args.analyze_only:
        if args.llama_cpp_dir is None:
            parser.error("--llama-cpp-dir is required for GGUF export")
        for tool in ("convert_hf_to_gguf.py", "build/bin/llama-quantize"):
            if not (args.llama_cpp_dir / tool).is_file():
                parser.error(f"Missing llama.cpp tool: {args.llama_cpp_dir / tool}")
    if not 0 < args.max_tokens < args.n_ctx:
        parser.error("Require 0 < --max-tokens < --n-ctx")
    if not args.analyze_only and (args.output_dir / "adapter").exists():
        parser.error("Adapter already exists; choose a new --output-dir")

    hf_tokenizer = None
    if not args.analyze_only:
        from transformers import AutoTokenizer

        hf_tokenizer = AutoTokenizer.from_pretrained(
            str(MODELS_DIR / args.hf_model),
            local_files_only=True,
            use_fast=True,
        )

    examples, report = prepare(args, hf_tokenizer)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    report_path = args.output_dir / "audit.json"
    write_json(report_path, report)
    print(json.dumps({k: v for k, v in report.items() if k != "sample_audit"}, indent=2))
    print(f"Audit: {report_path}")
    if args.analyze_only:
        return
    if not examples:
        raise SystemExit("No eligible SFT examples. See audit.json.")
    train(args, examples, hf_tokenizer)
    subprocess.run(
        [
            sys.executable,
            str(Path(__file__).with_name("export_gguf.py")),
            "--hf-model",
            args.hf_model,
            "--adapter",
            str(args.output_dir / "adapter"),
            "--output-dir",
            str(args.output_dir / "gguf"),
            "--llama-cpp-dir",
            str(args.llama_cpp_dir),
            "--quantization",
            args.quantization,
            "--n-ctx",
            str(args.n_ctx),
            "--max-tokens",
            str(args.max_tokens),
            "--compression-tokens",
            str(args.compression_tokens),
            "--n-threads",
            str(args.n_threads),
            "--compressor",
            args.compressor,
            "--compressor-kwargs",
            args.compressor_kwargs,
        ],
        check=True,
    )


if __name__ == "__main__":
    main()
