# Odroid H4 Ultra

**Role in PicoCluster Claw:** General-purpose node. Runs the portal, ThreadWeaver, LiteLLM,
and OpenClaw services. Also has 48 GB RAM — more than any GPU in the cluster.  
**Role in SMEEP:** Negative result. Documents the CPU inference wall for agent workloads.

---

## Hardware specs

| Spec | Value |
|------|-------|
| CPU | Intel N97 (Alder Lake-N, 4-core/4-thread, 3.6 GHz burst) |
| GPU | Intel UHD (no ML acceleration worth measuring) |
| RAM | 48 GB DDR5 |
| Storage | NVMe SSD |
| OS | Ubuntu 22.04 |
| Inference | Ollama CPU-only |
| AVX support | AVX-512 VNNI ✅ |

48 GB of RAM sounds like plenty for a 14B model. It is. RAM is not the bottleneck.

---

## The CPU inference wall

The bottleneck is **token generation speed**, not memory capacity.

| Quantization | Speed | Cause |
|-------------|:-----:|-------|
| Q4_0 | ~0.33 tok/s | Generic arithmetic fallback |
| Q4_K_M | ~6.4 tok/s | AVX-512 VNNI kernel path |

This 19× difference is entirely explained by llama.cpp's CPU kernel architecture.
Q4_K_M (K-quant format) has hand-written AVX-512 VNNI kernels that map directly onto
Intel's vector neural network instructions. Q4_0 falls back to generic arithmetic.
Both models have the same parameter count. Only the quantization format differs.

See [quantization guide](../quantization.md) for the full explanation.

---

## Why Q4_K_M at 6.4 tok/s still isn't enough

6.4 tok/s sounds reasonable. It isn't, for agent work.

OpenClaw sends ~9,000–10,000 characters per tool call in a lean configuration — roughly
2,500–3,000 tokens of **prefill** before the model generates a single token of response.

At 6.4 tok/s, 3,000 tokens of prefill = **7.8 minutes** of prefill alone.

For a 14B model, prefill is proportionally longer. Even at 3× timeout (360s), 12–22B
models on the H4 cannot complete a single T2+ tool call.

| Model | Quant | Speed | Prefill (3k tok) | Timeout |
|-------|-------|:-----:|:----------------:|:-------:|
| Mistral-7B | Q4_0 | 0.33 | ~150 min | ❌ |
| Mistral-7B | Q4_K_M | 6.4 | ~7.8 min | ❌ |
| Qwen2.5:14B | Q4_K_M | ~3.2 | ~15.6 min | ❌ |
| Qwen3:14B | Q4_K_M | ~3.0 | ~16.7 min | ❌ |
| Mistral-Nemo:12B | Q4_K_M | ~3.8 | ~13.2 min | ❌ |

*At 3× timeout = 360s = 6 minutes. None of these complete before timeout.*

---

## Benchmark results

### First run (Q4_0, May 19–20, 2026)

12 models tested, 4B–24B. Q4_0 quantization.

**Result:** Near-complete failure above T1. Most 8B+ models timed out before completing
a single tool call. Not a model capability failure — the models couldn't finish reading
the prompt.

**Root cause (identified after):** Q4_0 at 0.33 tok/s. Should have been Q4_K_M.

### Corrected run (Q4_K_M, 3× timeouts, May 21, 2026)

Models: `hermes3:8b`, `mistral-nemo:12b`, `qwen2.5:14b`, `qwen3:14b`, `mistral-small:22b`  
Preload timeout: 450s (3× normal). Task timeout: 360s.

**Result:** Still failed T2+. qwen3:14b couldn't even load within 450s.

| Model | T1 | T2 | T3 | T4 | Notes |
|-------|:--:|:--:|:--:|:--:|-------|
| hermes3:8b | ✅ | ❌ | ❌ | ❌ | Timeout on first tool call |
| mistral-nemo:12b | ✅ | ❌ | ❌ | ❌ | Timeout on first tool call |
| qwen2.5:14b | ✅ | ❌ | ❌ | ❌ | Timeout on first tool call |
| qwen3:14b | ❌ | — | — | — | Failed to load within 450s |
| mistral-small:22b | ✅ | ❌ | ❌ | ❌ | Timeout on first tool call |

**Conclusion:** The H4's CPU inference is too slow for interactive agent work above T1,
even with Q4_K_M and 3× timeouts. A GPU (CUDA or Metal) is required for agent work
above 4B models.

---

## What the H4 is actually good for

The H4 Ultra excels at everything *except* inference:

- **Service hosting**: Portal, ThreadWeaver, LiteLLM proxy, OpenClaw, databases — all
  run well, with plenty of RAM and CPU for concurrent connections
- **Context management**: AgentStateGraph and large conversation histories fit easily
- **File I/O intensive tasks**: Log processing, vector storage, document indexing
- **Coordination**: Routing requests, managing model selection, load balancing

In the PicoCluster Claw, the H4 runs these services so the Jetson can focus on inference.

---

## Lessons learned

1. **RAM ≠ inference capability.** 48 GB of RAM with no GPU is worse for agent work than
   8 GB of unified memory with CUDA. The ratio of memory to compute is all wrong on CPU.

2. **Q4_0 is a trap.** The default Ollama pull is often Q4_0. Always verify:
   ```bash
   ollama show <model> --verbose | grep quantization
   ```

3. **The H4 is not a proxy for Orin NX.** This was tested directly: we were hoping 14B
   models on the H4's 48 GB RAM would approximate what an Orin NX (16 GB unified, CUDA)
   could do. They don't — the NX has fast CUDA inference where the H4 has slow CPU
   inference. The bottleneck is completely different.

4. **The H4 failure is useful data.** It defines the CPU floor. If you're choosing between
   running inference on a fast CPU or a small GPU, choose the small GPU every time for
   agent workloads.

---

*Part of [SMEEP — Small Model Evaluation and Experimentation Platform](../README.md).*
