"""
Global AURA settings. Loaded once as a singleton via get_settings().
Override any of these with environment variables, e.g. AURA_MOE_MODEL=qwen2.5:14b
"""
from functools import lru_cache
from pydantic_settings import BaseSettings
from typing import Optional


class Settings(BaseSettings):
    # --- Ollama runtime ---
    ollama_host: str = "http://localhost:11434"
    dense_model: str = "qwen3:8b"
    moe_model: str = "qwen3:14b"   # swap for your local MoE tag
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"

    # --- context windows ---
    dense_ctx_tokens: int = 4096 # 8192
    moe_ctx_tokens: int = 8192  # 16384
    dense_max_memory_chunks: int = 2
    moe_max_memory_chunks: int = 5

    # --- sampling ---
    # CONFIRMED MISSING previously: dense_model.py/moe_model.py sent no
    # temperature/top_p/seed to Ollama at all, so generation was entirely
    # governed by whatever default the pulled model tag's own Modelfile
    # carries (invisible to this repo) — consistent with the observed
    # byte-identical repeated answers if that default happens to be
    # temperature 0 / a pinned seed. These are moderate, commonly-used
    # "natural but controlled" defaults, not a blind bump to something
    # extreme — override via AURA_DENSE_TEMPERATURE etc. if you want to
    # tune further. seed is intentionally left unset (None) so Ollama uses
    # a fresh random seed per call instead of a fixed one.
    dense_temperature: float = 0.7
    dense_top_p: float = 0.9
    moe_temperature: float = 0.7
    moe_top_p: float = 0.9

    # --- routing ---
    moe_threshold: float = 0.6          # weighted score >= this -> moe
    hybrid_threshold: float = 0.85      # weighted score >= this -> hybrid (moe draft + dense refine)
    memory_score_floor: float = 0.35    # discard retrieved chunks below this cosine score

    # --- VRAM ledger (GB), tuned for RTX 3060 12GB ---
    vram_total_gb: float = 12.0
    vram_safety_margin_gb: float = 1.0
    vram_dense_gb: float = 5.0
    vram_moe_gb: float = 6.0
    vram_embedding_gb: float = 0.1
    moe_idle_unload_seconds: int = 60 # 180

    model_priority: dict = {"dense": 10, "embedding": 9, "moe": 7}

    # --- Background ---
    
    background_mode: bool = True

    # --- memory / RAG ---
    vector_store_path: str = "memory/store/aura.index"
    knowledge_dir: str = "memory/docs"  # directory scanned by POST /memory/rebuild
    chunk_size_tokens: int = 500
    chunk_overlap_tokens: int = 50
    retrieval_top_k: int = 5

    # --- tools ---
    code_exec_timeout_s: int = 8
    code_exec_memory_mb: int = 256

    # --- server ---
    host: str = "0.0.0.0"
    port: int = 8000
    cors_origins: list[str] = ["http://localhost:5173", "http://localhost:3000"]

    class Config:
        env_prefix = "AURA_"
        env_file = ".env"


@lru_cache
def get_settings() -> Settings:
    return Settings()
