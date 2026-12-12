# bolbahi-llm

Self-hosted intent fallback: llama.cpp `llama-server` + Qwen2.5-3B-Instruct (GGUF Q4_K_M), baked into the image.
Runs as a non-essential sidecar in the BolBahi Fargate task (`-c llmImageTag=<tag>`); the backend calls it at
`http://127.0.0.1:8090/v1/chat/completions` only when the deterministic lexicon parser can't classify a sentence
and Bedrock is unavailable. The caller's words are translated to English with Amazon Translate first; every
amount and member the model returns must match what the deterministic parser heard (see `backend/app/nlu/local_llm.py`).

Licence: Qwen2.5-3B is released under the Qwen Research License (non-commercial), the same constraint the
MMS-TTS voices (CC-BY-NC) already carry for this demo. For commercial use swap `MODEL_URL` to an Apache-2.0
model such as Qwen2.5-1.5B-Instruct or Qwen2.5-7B-Instruct.

Benchmark (16 free-phrasing sentences in 9 languages, `scripts/bench_local_llm.py`, 2 laptop threads):
Qwen2.5-3B 13/16 correct, median 3.1 s; Qwen2.5-1.5B 11/16, median 2.4 s. All misses end in a clarifying question
or a keypad read-back, never in a write.
