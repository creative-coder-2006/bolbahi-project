# Self-hosted open-weight LLM for BolBahi's intent fallback (used when Amazon Bedrock is unavailable).
# llama.cpp's server (OpenAI-compatible, JSON-schema constrained output) with the model baked in at build time,
# so the running task never downloads anything. Model: Qwen2.5-3B-Instruct, GGUF Q4_K_M (~2 GB).
FROM curlimages/curl:8.11.1 AS model
ARG MODEL_URL=https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF/resolve/main/qwen2.5-3b-instruct-q4_k_m.gguf
RUN curl -fsSL --retry 5 -o /tmp/model.gguf "$MODEL_URL"

FROM ghcr.io/ggml-org/llama.cpp:server
COPY --from=model /tmp/model.gguf /models/model.gguf
# llama-server reads LLAMA_ARG_* env vars. Small context: one short sentence + a fixed, cached prompt.
ENV LLAMA_ARG_MODEL=/models/model.gguf LLAMA_ARG_HOST=0.0.0.0 LLAMA_ARG_PORT=8090 \
    LLAMA_ARG_CTX_SIZE=4096 LLAMA_ARG_THREADS=2 LLAMA_ARG_N_PARALLEL=1
EXPOSE 8090
