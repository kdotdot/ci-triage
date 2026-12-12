"""Merge a PEFT adapter and export comparable base/tuned quantized GGUF models."""

import argparse
import gc
import json
import shutil
import subprocess
import sys
from pathlib import Path

from ci_triage.configuration import PipelineConfig, load_pipeline_config
from ci_triage.configuration.registry import compressor_identifier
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


def pipeline_configs(args, models):
    """Validate export settings before expensive conversion, without loading weights."""
    compressor = compressor_identifier(args.compressor)
    configs = {}
    for name, path in models.items():
        data = load_pipeline_config("qwen3-base").model_dump()
        data.update(name=name, compression_max_tokens=args.compression_tokens)
        data["model"] = {"name": "qwen3-" + name, "version": args.quantization}
        data["tokenizer"]["kwargs"] = {"model_name": str(models["base"])}
        data["compressor"] = {"type": compressor, "kwargs": json.loads(args.compressor_kwargs)}
        data["diagnoser"]["kwargs"] = {
            "model_name": str(path),
            "n_ctx": args.n_ctx,
            "max_tokens": args.max_tokens,
            "n_threads": args.n_threads,
            "n_gpu_layers": 0,
        }
        configs[name] = PipelineConfig.model_validate(data)
    return configs


def write_comparison(args, models):
    """Production definitions plus the existing isolated-component experiments."""
    configs = pipeline_configs(args, models)
    for name, config in configs.items():
        data = config.model_dump(mode="json")
        lines = [f"{key} = {toml_value(data[key])}" for key in ("name", "schema_version", "compression_max_tokens")]
        for section in ("model", "tokenizer", "compressor", "diagnoser", "policy"):
            lines.extend(["", f"[{section}]"])
            lines.extend(f"{key} = {toml_value(value)}" for key, value in data[section].items())
        (args.output_dir / f"{name}-pipeline.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    # The legacy catalogues serve isolated experiments only. End-to-end always
    # builds the external pipeline TOMLs via ci_triage.configuration.
    from ci_triage.configuration.registry import COMPRESSORS

    lines = [
        "seed = 42",
        f"pipelines = {toml_value([f'./{name}-pipeline.toml' for name in configs])}",
        f"max_tokens = {args.compression_tokens}",
        "[tokenizer]",
        'name = "qwen"',
        'factory = "ci_triage.tokenizer:LlamaCppTokenizer"',
        "[tokenizer.kwargs]",
        f"model_name = {toml_value(str(models['base']))}",
        "[[compressors]]",
        'name = "compression"',
        f"factory = {toml_value(COMPRESSORS[configs['base'].compressor.type])}",
        f"kwargs = {toml_value(configs['base'].compressor.kwargs)}",
        "[[policies]]",
        'name = "rules"',
        'factory = "ci_triage.decision.rule_based_policy:RuleBasedDecisionPolicy"',
        f"kwargs = {toml_value(configs['base'].policy.kwargs)}",
    ]
    for name, config in configs.items():
        lines.extend(
            [
                "[[diagnosers]]",
                f"name = {toml_value(name)}",
                'factory = "ci_triage.diagnosis.llama_cpp_diagnoser:LlamaCppDiagnoser"',
                f"kwargs = {toml_value(config.diagnoser.kwargs)}",
            ]
        )
    path = args.output_dir / "comparison.toml"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def save_base_and_tuned(base_path, adapter, base_destination, tuned_destination):
    """Serialize both checkpoints from the same loaded base, before/after LoRA."""
    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer

    base = AutoModelForCausalLM.from_pretrained(
        str(base_path),
        dtype=torch.float16,
        device_map={"": "cpu"},
        local_files_only=True,
    )
    tokenizer = AutoTokenizer.from_pretrained(str(base_path), local_files_only=True)

    def save_checkpoint(model, destination):
        # Do not silently re-tie weights after merging: that could discard updates.
        if model.config.tie_word_embeddings:
            embeddings = model.get_input_embeddings().weight
            output = model.get_output_embeddings().weight
            if embeddings.data_ptr() != output.data_ptr():
                raise RuntimeError(f"Expected shared embedding/output weights: {destination}")
        model.config.use_cache = True
        model.save_pretrained(str(destination), safe_serialization=True)
        tokenizer.save_pretrained(str(destination))

    save_checkpoint(base, base_destination)
    model = PeftModel.from_pretrained(base, str(adapter), local_files_only=True)
    merged = model.merge_and_unload(safe_merge=True)
    save_checkpoint(merged, tuned_destination)
    del model, merged, base
    gc.collect()


def verify_gguf_pair(base_path, tuned_path, checkout):
    """Require equal tensor layout and precision, not equal trained weights."""
    # Use the GGUF reader from the same llama.cpp checkout as the converter.
    sys.path.insert(0, str(checkout / "gguf-py"))
    try:
        from gguf import GGUFReader
    finally:
        sys.path.pop(0)

    def signature(path):
        reader = GGUFReader(str(path))
        return {
            tensor.name: (tuple(int(dim) for dim in tensor.shape), tensor.tensor_type.name) for tensor in reader.tensors
        }

    base = signature(base_path)
    tuned = signature(tuned_path)
    missing = sorted(base.keys() - tuned.keys())
    extra = sorted(tuned.keys() - base.keys())
    mismatched = {
        name: {"base": base[name], "tuned": tuned[name]}
        for name in sorted(base.keys() & tuned.keys())
        if base[name] != tuned[name]
    }
    if not base or missing or extra or mismatched:
        raise RuntimeError(
            f"GGUF tensor signature mismatch: {base_path.name} / {tuned_path.name}\n"
            + json.dumps({"missing_in_tuned": missing, "extra_in_tuned": extra, "mismatched": mismatched}, indent=2)
        )
    print(f"Verified matching tensor signatures: {base_path.name} / {tuned_path.name} ({len(base)} tensors)")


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
    pipeline_configs(args, {name: args.output_dir / f"{name}-{args.quantization}.gguf" for name in ("base", "tuned")})
    args.output_dir.mkdir(parents=True, exist_ok=False)
    normalized_path = args.output_dir / "base-hf"
    merged_path = args.output_dir / "merged-hf"
    save_base_and_tuned(base_path, adapter, normalized_path, merged_path)
    models = {}
    unquantized_models = {}
    for name, source in [("base", normalized_path), ("tuned", merged_path)]:
        unquantized = args.output_dir / f"{name}-F16.gguf"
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
        unquantized_models[name] = unquantized
    verify_gguf_pair(unquantized_models["base"], unquantized_models["tuned"], checkout)

    for name, unquantized in unquantized_models.items():
        quantized = args.output_dir / f"{name}-{args.quantization}.gguf"
        subprocess.run([str(quantizer), str(unquantized), str(quantized), args.quantization], check=True)
        if not quantized.is_file() or quantized.stat().st_size == 0:
            raise RuntimeError(f"Quantizer produced no model: {quantized}")
        models[name] = quantized
    verify_gguf_pair(models["base"], models["tuned"], checkout)
    config = write_comparison(args, models)
    if not args.keep_intermediates:
        for path in unquantized_models.values():
            path.unlink()
        shutil.rmtree(normalized_path)
        shutil.rmtree(merged_path)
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
    parser.add_argument(
        "--keep-intermediates", action="store_true", help="Keep the serialized HF checkpoints and F16 GGUF files"
    )
    export(parser.parse_args())


if __name__ == "__main__":
    main()
