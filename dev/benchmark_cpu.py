import json
import math
import sys
import time

import psutil
from llama_cpp import Llama

N_RUNS = 20
N_CTX = 2048
MAX_TOKENS = 192
THREADS = psutil.cpu_count(logical=False) or 4

model = Llama(
    model_path=sys.argv[1],
    n_ctx=N_CTX,
    n_gpu_layers=0,
    n_threads=THREADS,
    verbose=False,
)

# Synthetic CI log
log = "INFO: Compiling source files successfully.\n" * 150
log += "\nsrc/index.ts(12,5): error TS2322: Type mismatch."

prompt = (
    "<|im_start|>system\n"
    "You diagnose CI failures. Return compact JSON containing "
    "cause, proposed_action, confidence and root_cause."
    "<|im_end|>\n"
    f"<|im_start|>user\n{log}<|im_end|>\n"
    "<|im_start|>assistant\n<think>\n\n</think>\n\n"
)

latencies = []

# First iteration is warm-up
for i in range(N_RUNS + 1):
    model.reset()

    start = time.perf_counter()

    result = model.create_completion(
        prompt=prompt,
        max_tokens=MAX_TOKENS,
        temperature=0,
        stop=["<|im_end|>"],
    )

    elapsed = time.perf_counter() - start

    if i > 0:
        latencies.append(elapsed)

    print(f"Run {i:02d}: {elapsed:.2f}s", flush=True)

# Peak process memory
if sys.platform == "win32":
    peak_bytes = psutil.Process().memory_info().peak_wset
else:
    import resource

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    peak_bytes = peak if sys.platform == "darwin" else peak * 1024

p95 = sorted(latencies)[math.ceil(0.95 * N_RUNS) - 1]
ram_gb = peak_bytes / 1e9

print("\nModel response:")
print(result["choices"][0]["text"])

print("\nBenchmark:")
print(
    json.dumps(
        {
            "threads": THREADS,
            "prompt_tokens": result["usage"]["prompt_tokens"],
            "completion_tokens": result["usage"]["completion_tokens"],
            "mean_latency_s": sum(latencies) / N_RUNS,
            "p95_latency_s": p95,
            "peak_ram_gb": ram_gb,
            "latency_pass": p95 <= 10,
            "memory_pass": ram_gb <= 6,
        },
        indent=4,
    )
)
