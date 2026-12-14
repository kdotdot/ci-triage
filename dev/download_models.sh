# BF16: 0.6B, 1.7B, 4B y 8B
for size in 0.6B 1.7B 4B 8B; do
    hf download "Qwen/Qwen3-$size" \
        --local-dir "$MODELS_DIR/Qwen/Qwen3-$size"
done

# GGUF Q4_K_M: 0.6B, 1.7B, 4B, 8B y 14B
for size in 0.6B 1.7B 4B 8B 14B; do
    hf download "Qwen/Qwen3-$size-GGUF" \
        --include '*Q4_K_M*.gguf' \
        --local-dir "$MODELS_DIR/Qwen/Qwen3-$size-GGUF"
done