# Jetson Orin Nano Super 8GB

**Role in PicoCluster Claw:** Primary inference node. Runs Ollama with CUDA backend.  
**Role in SMEEP:** Reference GPU inference platform for 3–8B model benchmarking.

---

## Hardware specs

| Spec | Value |
|------|-------|
| CPU | 6-core Arm Cortex-A78AE |
| GPU | 1024-core Ampere (40 CUDA TOPs) |
| RAM | 8 GB LPDDR5, unified (CPU + GPU share) |
| Storage | NVMe SSD (in PicoCluster Claw config) |
| OS | Ubuntu 22.04 (JetPack 6) |
| Inference | Ollama + CUDA |

**Unified memory** is the key constraint: the 8 GB is shared between CPU and GPU.
A 4B model at Q4_K_M uses ~2.8 GB; an 8B model uses ~5.1 GB. That leaves headroom
for the OS, OpenClaw, and other containers — but 8B is near the practical ceiling.

---

## Model fit guide

| Model size | Quantization | VRAM use | Fits? | Notes |
|-----------|-------------|:--------:|:-----:|-------|
| 3B | Q4_K_M | ~2.0 GB | ✅ | Fast, minimal load time |
| 4B | Q4_K_M | ~2.8 GB | ✅ | Sweet spot for this platform |
| 7B | Q4_K_M | ~4.4 GB | ✅ | Works with some headroom |
| 8B | Q4_K_M | ~5.1 GB | ✅ | Near limit; avoid Q8_0 |
| 8B | Q8_0 | ~8.5 GB | ⚠️ | OOM risk with OS overhead |
| 12B | Q4_K_M | ~7.6 GB | ❌ | Exceeds unified memory |
| 14B | Q4_K_M | ~8.9 GB | ❌ | Will not load |

**Rule:** Stay at 8B Q4_K_M or smaller. Q8_0 on 8B models is marginal and actually
scored worse than Q4_K_M in testing (speed matters more than precision at this scale).

See [quantization guide](../quantization.md) for details on why Q4_K_M beats Q8_0 here.

---

## Inference characteristics

| Model | Tokens/sec (gen) | Load time | Notes |
|-------|:---------------:|:---------:|-------|
| granite4.1:8b | ~15 tok/s | ~12s | Best structured tool use |
| qwen2.5:7b | ~20 tok/s | ~8s | Best natural-language |
| nemotron-3-nano:4b | ~35 tok/s | ~5s | Fast, good reasoning |
| qwen3.5:4b | ~30 tok/s | ~6s | Good web tasks |
| llama3.1:8b | ~15 tok/s | ~12s | Baseline 8B |
| llama3.2:3b | ~50 tok/s | ~3s | Fastest, weakest tool use |

*Measured at MAXN power mode (15W). Idle/5W mode significantly slower.*

### Power modes

```bash
# Check current power mode
sudo nvpmodel -q

# Set to MAXN (max performance, 15W)
sudo nvpmodel -m 0

# Set to 5W (fan-off, quiet)
sudo nvpmodel -m 1
```

**For benchmarking:** Always run at MAXN. Power mode affects inference speed by 2–3×.

---

## Benchmark results summary

See [Orin Nano — May 2026](../benchmarks/orin-nano-2026-05.md) for full results.

**T1–T4 validated models (pass T2+):**
- `granite4.1:8b` — 10/10. Best structured tool use. Needs explicit prompts.
- `qwen2.5:7b` — 9/10. Best natural-language interpretation. New as of v2 testing.
- `nemotron-3-nano:4b` — 9/10. Best at reasoning about tool output.
- `qwen3.5:4b` — 8/10. Good web research tasks.

**Cap+workflow (30 tasks, with tool context):**

| Model | Score | Notes |
|-------|:-----:|-------|
| qwen2.5:7b | 14/30 | Best on this platform |
| granite4.1:8b | 12/30 | Reliable; needs structured prompts |
| nemotron-3-nano:4b | 12/30 | Strong reasoning, weaker web |
| llama3.1:8b | 11/30 | General purpose |
| qwen3.5:4b | 9/30 | Good web; weaker chaining |
| phi4-mini:3.8b | TBD | |

---

## What these models can and can't do

| Capability | 4B models | 7–8B models |
|-----------|:---------:|:-----------:|
| Single tool call | ✅ reliable | ✅ reliable |
| Read command output | ✅ | ✅ |
| Natural language → exec | ⚠️ model-dependent | ✅ |
| Multi-tool chain (2–3 steps) | ⚠️ partial | ⚠️ improving |
| Cron scheduling (with schema hint) | ✅ | ✅ |
| Web research + synthesize | ⚠️ nemotron only | ✅ |
| Complex reasoning + tools | ❌ | ⚠️ |

**The ceiling for 4B models** is natural-language command interpretation — they can
follow explicit tool instructions but struggle when the user doesn't name the tool.
7B models show meaningful improvement here.

---

## JetPack 6 notes

- **Ollama CUDA**: Built from source or via official Jetson packages. Standard
  `apt install ollama` does not include CUDA support on JetPack 6.
- **Container runtime**: Uses NVIDIA Container Toolkit. Pass `--gpus all` or equivalent.
- **`OLLAMA_KEEP_ALIVE`**: Default 5 minutes. For agent work, set to at least `30m` to
  avoid model unload/reload between tasks. LED can get stuck in "inference" mode otherwise.
- **Thermal throttling**: Under sustained MAXN load, the Orin Nano may throttle. Monitor
  with `cat /sys/class/thermal/thermal_zone0/temp` (threshold ~80°C).

---

*Part of [SMEEP — Small Model Evaluation and Experimentation Platform](../README.md).*
