# AURA Reference Configuration

This note describes the reference configuration AURA's defaults are
tuned for. It is an example setup, not a requirement — adjust
`backend/config/settings.py` (or the matching `AURA_` environment
variables) for your own hardware.

## Target Machine Class

- OS: Windows 11 (primary development platform; Linux/macOS should
  work with path adjustments)
- GPU: a 12 GB VRAM-class NVIDIA GPU — the VRAM ledger in
  `backend/config/settings.py` (`vram_total_gb`, per-model
  allocations, safety margin) is tuned for 12 GB total
- System RAM: enough to hold the FAISS index and model metadata in
  memory (the index lives in RAM; see below)

If your GPU has less VRAM, reduce `vram_total_gb` / per-model
allocations so the ledger loads models more conservatively.

## AI Runtime

Local inference via Ollama (`http://localhost:11434` by default):

- Dense model: `qwen3:8b`
- MoE model: `qwen3:14b`
- (Other Ollama tags can be substituted via `AURA_DENSE_MODEL` /
  `AURA_MOE_MODEL`.)

## Memory System

- Vector database: FAISS (CPU) with a numpy fallback
- Embedding model: `sentence-transformers/all-MiniLM-L6-v2`
- Embedding dimension: 384
- Storage: local FAISS index with JSON metadata under
  `memory/store/` (git-ignored; rebuilt by `POST /memory/rebuild`)
- Knowledge documents for indexing live in `memory/docs/` — the
  small sample documents shipped here are placeholders; replace them
  with your own documents and rebuild the index.
