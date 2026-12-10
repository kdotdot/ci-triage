import re
from dataclasses import dataclass
from diagnostic_patterns import line_relevance
from transformers import AutoTokenizer


def count_tokens(tokenizer: AutoTokenizer, text: str) -> int:
    return len(tokenizer.encode(text, add_special_tokens=False))


# --INDEXING--
# O(n)
def index_log(log: list[str]) -> list[str]:
    return [f"{i + 1} {text}" for i, text in enumerate(log)]
    # return "\n".join([f"{i + 1} {text}" for i, text in enumerate(lines)])


# --NORMALIZATION--
TIMESTAMP_PATTERN = re.compile(
    r"^\d{4}-\d{2}-\d{2}T"
    r"\d{2}:\d{2}:\d{2}"
    r"(?:\.\d+)?Z(?: |$)"
)
ANSI_PATTERN = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


def remove_timestamps(text: str) -> str:
    return TIMESTAMP_PATTERN.sub("", text, count=1)


def remove_ansi(text: str) -> str:
    return ANSI_PATTERN.sub("", text)


def standardize_eol(text: str) -> str:
    return text.removesuffix("\r")


def remove_BOM(text: str) -> str:
    return text.removeprefix("\ufeff")


# O(n)
def normalize(log: list[str]) -> list[str]:
    normalized = []
    for i, text in enumerate(log):
        text = standardize_eol(text)
        if i == 0:
            text = remove_BOM(text)
        text = remove_ansi(text)
        text = remove_timestamps(text)
        normalized.append(text)
    return normalized


# --DIAGNOSTICO--


@dataclass(slots=True)
class Block:
    start: int
    end: int
    relevance: float
    tokens: int = 0
    priority: float = 0.0


def build_blocks(
    log: list[str],
    before: int = 3,
    after: int = 8,
    max_block_lines: int = 32,
) -> list[Block]:
    if before < 0 or after < 0:
        raise ValueError("Invalid context window")
    if max_block_lines < before + after + 1:
        raise ValueError("Block limit smaller than context window")

    blocks: list[Block] = []
    n = len(log)
    # Calculate relevance without original line indices
    scores = [line_relevance(line.partition(" ")[2]) for line in log]
    if not scores:
        return [], None

    threshold = 0.70
    max_score = max(scores)
    if max_score < threshold:
        if max_score >= 0.30:
            threshold = 0.30
        elif max_score >= 0.20:
            threshold = 0.20
        else:
            return [], None

    for i, score in enumerate(scores):
        if score < threshold:
            continue
        start = max(0, i - before)
        end = min(n, i + after + 1)
        relevance = max(scores[start:end])
        # Merge overlapping windows if they fit within the limit
        if blocks:
            previous = blocks[-1]
            merged_end = max(previous.end, end)
            if start < previous.end and merged_end - previous.start <= max_block_lines:
                previous.end = merged_end
                previous.relevance = max(previous.relevance, relevance)
                continue
        blocks.append(Block(start=start, end=end, relevance=relevance))
    return blocks, threshold


def rank_blocks(
    log: list[str],
    blocks: list[Block],
    tokenizer,
    alpha: float = 0.5,
) -> list[Block]:
    if not 0 <= alpha <= 1:
        raise ValueError("alpha must be between 0 and 1")
    for block in blocks:
        text = "\n".join(log[block.start : block.end])
        block.tokens = len(
            tokenizer.encode(
                text,
                add_special_tokens=False,
            )
        )
        block.priority = block.relevance / max(1, block.tokens) ** alpha
    return sorted(blocks, key=lambda b: (-b.priority, -b.relevance, b.tokens, b.start))


def render_blocks(log: list[str], blocks: list[Block]) -> str:
    indices = {i for block in blocks for i in range(block.start, block.end)}
    return "\n".join(log[i] for i in sorted(indices))


def select_blocks(
    log: list[str],
    blocks: list[Block],
    tokenizer,
    max_tokens: int = 4096,
) -> list[Block]:

    if max_tokens <= 0:
        raise ValueError("max_tokens must be greater than 0")

    def count_tokens(text: str) -> int:
        return len(
            tokenizer.encode(
                text,
                add_special_tokens=False,
            )
        )

    selected: list[Block] = []
    selected_indices: set[int] = set()
    used_tokens = 0

    # Greedy selection
    for block in blocks:
        new_indices = [i for i in range(block.start, block.end) if i not in selected_indices]

        if not new_indices:
            continue

        # Reuse cached token count if there is no overlap
        if len(new_indices) == block.end - block.start:
            cost = block.tokens
        else:
            text = "\n".join(log[i] for i in new_indices)
            cost = count_tokens(text)

        # Estimate separator cost
        if selected:
            cost += 1

        if used_tokens + cost > max_tokens:
            continue

        selected.append(block)
        selected_indices.update(new_indices)
        used_tokens += cost

    # Verify exact token budget
    while selected:
        result = render_blocks(log, selected)

        if count_tokens(result) <= max_tokens:
            break

        # Remove the lowest-priority selected block
        selected.pop()

    return selected


# --FALLBACK--
def positional_fallback(
    log: list[str],
    tokenizer,
    max_tokens: int = 4096,
    head_ratio: float = 0.20,
) -> str:

    if max_tokens <= 0:
        raise ValueError("max_tokens must be greater than 0")
    if not 0 <= head_ratio <= 1:
        raise ValueError("head_ratio must be between 0 and 1")

    head_budget = int(max_tokens * head_ratio)

    head = []
    tail = []

    head_tokens = 0
    tail_tokens = 0

    # Select head
    for line in log:
        cost = count_tokens(tokenizer, line + "\n")
        if head_tokens + cost > head_budget:
            break
        head.append(line)
        head_tokens += cost

    # Transfer unused head budget to tail
    tail_budget = max_tokens - head_tokens

    # Select tail, avoiding overlap with head
    for i in range(len(log) - 1, len(head) - 1, -1):
        line = log[i]
        cost = count_tokens(tokenizer, line + "\n")
        if tail_tokens + cost > tail_budget:
            break
        tail.append(line)
        tail_tokens += cost
    tail.reverse()

    # Verify exact token budget
    result = "\n".join(head + tail)
    while count_tokens(tokenizer, result) > max_tokens:
        if head:
            head.pop()
        elif tail:
            tail.pop(0)
        else:
            break
        result = "\n".join(head + tail)

    return result


# -- DEDUPLICADO --
def deduplicate_blocks(
    log: list[str],
    blocks: list[Block],
) -> list[Block]:

    unique: dict[tuple[str, ...], Block] = {}

    for block in blocks:
        signature = tuple(line.partition(" ")[2] for line in log[block.start : block.end])

        previous = unique.get(signature)

        if previous is None or block.relevance > previous.relevance:
            unique[signature] = block

    return list(unique.values())


# --MAIN PREPROCESS FN--
def preprocess_log(log: str, tokenizer: AutoTokenizer, max_tokens: int = 4096) -> str:
    if max_tokens < 0:
        raise ValueError("max_tokens must be greater than 0")
    log = log.split("\n")
    if log[-1] == "\n":
        log.pop()  # Elimina la ultima linea del log si esta vacia

    log = normalize(log)
    log = index_log(log)

    blocks, threshold = build_blocks(log)

    print(f"{blocks= } {threshold= }")
    # Si no se encuentra ningun bloque devuelve head+tail
    if not blocks:
        print("BLOQUES NO ENCONTRADOS. USANDO FALLBACK HEAD+TAIL")
        return positional_fallback(log, tokenizer, max_tokens)
    blocks = deduplicate_blocks(log, blocks)
    blocks = rank_blocks(log, blocks, tokenizer)
    # for block in blocks:
    #     print(
    #         f"Lines: {block.start + 1}-{block.end} | "
    #         f"Relevance: {block.relevance:.2f} | "
    #         f"Tokens: {block.tokens} | "
    #         f"Priority: {block.priority:.5f}"
    #     )

    blocks = select_blocks(log, blocks, tokenizer, max_tokens)

    if not blocks:
        print("BLOQUES NO ENCONTRADOS. USANDO FALLBACK HEAD+TAIL")
        return positional_fallback(log, tokenizer, max_tokens)

    return render_blocks(log, blocks)


# -- METRICAS DE COMPRESION --
def compression_metrics(
    raw_log: str,
    processed_log: str,
    tokenizer,
    max_tokens: int = 4096,
) -> dict:

    if max_tokens <= 0:
        raise ValueError("max_tokens must be greater than 0")

    raw_tokens = len(tokenizer.encode(raw_log, add_special_tokens=False, verbose=False))

    processed_tokens = len(tokenizer.encode(processed_log, add_special_tokens=False, verbose=False))

    raw_lines = raw_log.count("\n") + int(bool(raw_log) and not raw_log.endswith("\n"))

    processed_lines = processed_log.count("\n") + int(
        bool(processed_log) and not processed_log.endswith("\n")
    )

    raw_chars = len(raw_log)
    processed_chars = len(processed_log)

    def ratio(a, b):
        return a / b if b else None

    def reduction(original, processed):
        return 1 - processed / original if original else None

    return {
        # Absolute metrics
        "raw_tokens": raw_tokens,
        "processed_tokens": processed_tokens,
        "raw_lines": raw_lines,
        "processed_lines": processed_lines,
        "raw_chars": raw_chars,
        "processed_chars": processed_chars,
        # Token compression
        "compression_ratio": ratio(raw_tokens, processed_tokens),
        "token_reduction_rate": reduction(raw_tokens, processed_tokens),
        "token_retention_rate": ratio(processed_tokens, raw_tokens),
        # Line compression
        "line_reduction_rate": reduction(raw_lines, processed_lines),
        "line_retention_rate": ratio(processed_lines, raw_lines),
        # Character compression
        "character_reduction_rate": reduction(raw_chars, processed_chars),
        # Token budget
        "max_tokens": max_tokens,
        "budget_utilization": processed_tokens / max_tokens,
        "remaining_tokens": max_tokens - processed_tokens,
        "within_budget": processed_tokens <= max_tokens,
    }


if __name__ == "__main__":
    import json
    import os
    import os.path as op
    from pathlib import Path

    model_path = Path(os.environ["MODELS_DIR"]).expanduser() / "Qwen/Qwen3-1.7B"
    tokenizer = AutoTokenizer.from_pretrained(model_path, local_files_only=True, use_fast=True)

    dev_manifest_path = Path(
        op.join(os.environ["DATASETS_DIR"], "raw_gh_logs/audit/splits/train_manifest.jsonl")
    ).expanduser()

    with open(dev_manifest_path, encoding="utf-8") as manifest:
        for _ in range(10):
            data = json.loads(manifest.readline())
            path = Path(op.join(os.environ["DATASETS_DIR"], data["rawPath"])).expanduser()
            print(f" \n \n{path= }")
            with open(path, "r", encoding="utf-8") as f:
                log = f.read()
            pp_log = preprocess_log(log, tokenizer)
            print(pp_log)

            metrics = compression_metrics(
                log,
                pp_log,
                tokenizer,
                max_tokens=4096,
            )
            print(json.dumps(metrics, indent=4))
            # print(f"{pp_log= }")
            # print("\n".join(pp_log))
