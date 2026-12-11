"""Merge a PEFT adapter and export comparable base/tuned quantized GGUF models."""

import argparse
import gc
import json
import subprocess
import sys
from pathlib import Path

from ci_triage.paths import MODELS_DIR

QUANTIZATIONS = ("Q4_K_M", "Q5_K_M", "Q8_0")


def toml_value(value):
    if isinstance(value, dict):
        return "{ " + ", ".join(f"{json.dumps(k)} = {toml_value(v)}" for k, v in value.items()) + " }"
    if isinstance(value, list):
        return "[" + ", ".join(toml_value(v) for v in value) + "]"
    if value is None:
        raise ValueError("TOML component kwargs cannot contain null")
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def write_comparison(args, models):
    """The two experiments differ only in model weights and their labels."""
    lines = [
        "seed = 42",
        f"max_tokens = {args.compression_tokens}",
        "[tokenizer]",
        'name = "qwen"',
        'factory = "ci_triage.tokenizer:LlamaCppTokenizer"',
        "[tokenizer.kwargs]",
        f"model_name = {toml_value(str(models['base']))}",
        "[[compressors]]",
        'name = "compression"',
        f"factory = {toml_value(args.compressor)}",
        f"kwargs = {toml_value(json.loads(args.compressor_kwargs))}",
        "[[policies]]",
        'name = "rules"',
        'factory = "ci_triage.decision.rule_based_policy:RuleBasedDecisionPolicy"',
    ]
    for name, path in models.items():
        lines.extend(
            [
                "[[diagnosers]]",
                f"name = {toml_value(name)}",
                'factory = "ci_triage.diagnosis.llama_cpp_diagnoser:LlamaCppDiagnoser"',
                "[diagnosers.kwargs]",
                f"model_name = {toml_value(str(path))}",
                f"n_ctx = {args.n_ctx}",
                f"max_tokens = {args.max_tokens}",
                f"n_threads = {args.n_threads}",
                "n_gpu_layers = 0",
                "[[pipelines]]",
                f"name = {toml_value(name)}",
                'factory = "ci_triage.pipeline:TriagePipeline"',
                'compressor = "compression"',
                f"diagnoser = {toml_value(name)}",
                'policy = "rules"',
                "[pipelines.model]",
                f"name = {toml_value('qwen3-' + name)}",
                f"version = {toml_value(args.quantization)}",
            ]
        )
    path = args.output_dir / "comparison.toml"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def merge_adapter(base_path, adapter, destination):
    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer

    base = AutoModelForCausalLM.from_pretrained(
        str(base_path),
        torch_dtype=torch.float16,
        device_map={"": "cpu"},
        local_files_only=True,
    )
    model = PeftModel.from_pretrained(base, str(adapter), local_files_only=True)
    merged = model.merge_and_unload(safe_merge=True)
    merged.config.use_cache = True
    merged.save_pretrained(str(destination), safe_serialization=True)
    AutoTokenizer.from_pretrained(str(base_path), local_files_only=True).save_pretrained(str(destination))
    del model, merged, base
    gc.collect()


def export(args):
    args.output_dir = args.output_dir.expanduser().resolve()
    base_path = (MODELS_DIR / args.hf_model).resolve()
    adapter = args.adapter.expanduser().resolve()
    checkout = args.llama_cpp_dir.expanduser().resolve()
    converter = checkout / "convert_hf_to_gguf.py"
    quantizer = checkout / "build/bin/llama-quantize"
    for path in (base_path / "config.json", adapter / "adapter_config.json", converter, quantizer):
        if not path.is_file():
            raise FileNotFoundError(path)
    if args.quantization not in QUANTIZATIONS:
        raise ValueError("Unsupported quantization")
    if not 0 < args.max_tokens < args.n_ctx or args.compression_tokens <= 0 or args.n_threads <= 0:
        raise ValueError("Invalid inference settings")
    # Fail before loading weights if kwargs cannot be represented in the evaluation config.
    toml_value(json.loads(args.compressor_kwargs))
    args.output_dir.mkdir(parents=True, exist_ok=False)
    merged_path = args.output_dir / "merged-hf"
    merge_adapter(base_path, adapter, merged_path)
    models = {}
    for name, source in [("base", base_path), ("tuned", merged_path)]:
        unquantized = args.output_dir / f"{name}-F16.gguf"
        quantized = args.output_dir / f"{name}-{args.quantization}.gguf"
        subprocess.run(
            [
                sys.executable,
                str(converter),
                str(source),
                "--outfile",
                str(unquantized),
                "--outtype",
                "f16",
            ],
            check=True,
        )
        subprocess.run([str(quantizer), str(unquantized), str(quantized), args.quantization], check=True)
        if not quantized.is_file() or quantized.stat().st_size == 0:
            raise RuntimeError(f"Quantizer produced no model: {quantized}")
        models[name] = quantized
    config = write_comparison(args, models)
    print(f"GGUF comparison configuration: {config}")
    return models


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hf-model", default="Qwen/Qwen3-1.7B")
    parser.add_argument("--adapter", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--llama-cpp-dir", type=Path, required=True)
    parser.add_argument("--quantization", choices=QUANTIZATIONS, default="Q4_K_M")
    parser.add_argument("--n-ctx", type=int, default=4096)
    parser.add_argument("--max-tokens", type=int, default=192)
    parser.add_argument("--compression-tokens", type=int, default=4096)
    parser.add_argument("--n-threads", type=int, default=8)
    parser.add_argument(
        "--compressor", default="ci_triage.compression.compressors.positive_rule_compressor:PositiveRuleCompressor"
    )
    parser.add_argument("--compressor-kwargs", default="{}")
    export(parser.parse_args())


if __name__ == "__main__":
    main()
