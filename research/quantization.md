# Model Quantization for Small-Model AI Agents

**Audience:** Anyone running local LLMs — on a Jetson, a Raspberry Pi, a Mac, an x86 desktop,
or anything in between.  
**TL;DR:** Always pull `Q4_K_M` for CPU inference. The reason why is worth understanding.

---

## What quantization is

A neural network is a table of numbers — billions of them — called weights. Training produces
these weights at high precision: 16-bit or 32-bit floats (FP16/BF16). A single 8-billion
parameter model in FP16 weighs about 16 GB. That doesn't fit in 8 GB of RAM.

Quantization compresses those weights to fewer bits. 4-bit quantization (Q4) stores each
weight in 4 bits instead of 16, shrinking the 16 GB model to roughly 4.5 GB — small enough
to load and run.

The tradeoff is precision loss. Some information is thrown away. How much, and which
information, depends entirely on the quantization scheme.

---

## The two schemes that matter: Q4_0 and Q4_K_M

### Q4_0 — simple, uniform

Q4_0 maps the range of weights in a block to 16 evenly-spaced bins and rounds each weight
to the nearest bin. It's simple, fast to compute, and universally supported.

The problem: weight distributions are not uniform. They cluster — most weights are near
zero, with a long thin tail in each direction. Uniform bins waste most of their resolution
on the tails where weights are sparse, and have too few bins in the dense center where
most of the model's information lives.

![Q4_0 vs Q4_K_M weight distribution](diagrams/quant-weight-distribution.svg)

### Q4_K_M — adaptive, block-aware

Q4_K_M (the "K-quant" family) uses a different approach. It divides weights into blocks and
fits the quantization bins to the actual distribution of weights within each block — more
bins where weights are dense, fewer where they're sparse. The "M" suffix means a mixed
strategy: some of the most sensitive layers are quantized at higher precision (Q6) while
the rest use Q4, balancing size and quality.

The result: for roughly the same file size as Q4_0, Q4_K_M preserves substantially more
of the model's information — particularly in the dense regions where most inference
decisions are made.

---

## The CPU performance cliff

Here's what nobody talks about in the same breath as quality: **Q4_0 and Q4_K_M perform
completely differently on CPU, even though they produce similar file sizes.**

![CPU vs GPU inference speed by quantization format](diagrams/quant-cpu-gpu-perf.svg)

| Format | Orin Nano GPU | x86 CPU (H4 Ultra) | Speedup |
|--------|:-------------:|:------------------:|:-------:|
| Q4_0   | ~5 tok/s      | 0.33 tok/s         | —       |
| Q4_K_M | ~4.8 tok/s    | 6.4 tok/s          | **19×** |

*Measured on Mistral-family 8B models. GPU: Jetson Orin Nano CUDA. CPU: Odroid H4 Ultra (x86, AVX-512).*

**The 19× difference is not a model quality effect — it's a CPU instruction set effect.**

[llama.cpp](https://github.com/ggerganov/llama.cpp), the inference engine under Ollama,
ships hand-written AVX-512 VNNI kernels specifically for the K-quant format. These kernels
map directly onto Intel's vector neural network instructions, doing many multiply-accumulate
operations per clock cycle. No equivalent kernel exists for Q4_0 on CPU — it falls back to
generic arithmetic, which is orders of magnitude slower.

On a GPU (CUDA or Metal), both formats run fast because the GPU has enough parallelism to
overcome the difference. The gap nearly disappears. On CPU, it's the difference between a
usable model and one that can't complete a single tool call before timing out.

**This is why the Odroid H4 Ultra — despite having 48 GB of RAM and a fast x86 processor —
failed every agent task above T1 even with 3× timeouts:** it was running Q4_0 models at
0.33 tok/s. After switching to Q4_K_M, inference jumped to 6.4 tok/s. The model didn't
change. Only the quantization format did.

---

## Where Q8_0 fits

Q8_0 stores weights at 8-bit precision — twice as many bits as Q4, so roughly twice the
file size. It's the closest you can get to the original FP16 quality while still fitting
in practical RAM.

![Quantization comparison: size, speed, quality](diagrams/quant-tradeoff.svg)

| Format | Size (8B model) | CPU speed | Quality vs FP16 |
|--------|:---------------:|:---------:|:---------------:|
| Q4_0   | ~4.5 GB         | 0.33 tok/s| −5 to −8%       |
| Q4_K_M | ~4.8 GB         | 6.4 tok/s | −2 to −4%       |
| Q8_0   | ~8.5 GB         | ~3 tok/s  | −0.5 to −1%     |

*CPU speeds on x86 AVX-512. Quality delta is perplexity-based approximation — actual
task performance varies by model and task type.*

For most small models (4B–8B), Q8_0 rarely justifies the cost:
- It needs roughly 2× the RAM — ruling it out for 8 GB devices running an 8B model
- On CPU it's slower than Q4_K_M because more data moves through cache per token
- Quality improvement over Q4_K_M is small — typically below the noise floor for
  agent task pass rates

**We tested this directly.** Running `nemotron-3-nano:4b` at Q8_0 vs Q4_K_M on the
Jetson Orin Nano:

| Quant  | Score (7 tasks) | Avg task time |
|--------|:---------------:|:-------------:|
| Q4_K_M | 6/7             | 33.7s         |
| Q8_0   | 3/7             | 39.8s         |

Q8_0 scored worse — not because it's a worse model, but because it was slower and hit
more timeouts. For interactive agent work, speed matters as much as weight precision.

The Q4_K_M result was better in every dimension.

---

## Practical rules

**For CPU inference (x86 AVX-512, ARM):**  
Always pull `Q4_K_M`. It's faster and more accurate than `Q4_0`, and better than `Q8_0`
for interactive use where you need results within seconds.

**For GPU inference (CUDA, Metal):**  
`Q4_K_M` is still a safe default. `Q4_0` is fine and marginally faster on some GPU
architectures. The difference is small enough that format consistency matters more than
micro-optimization.

**Check what you have:**
```bash
ollama show <model> --verbose | grep quantization
```

**If Ollama pulled the wrong format**, delete and re-pull with the explicit tag:
```bash
ollama rm mistral:7b
ollama pull mistral:7b-instruct-q4_K_M
```

Not all models have a `q4_K_M` tag in the Ollama library. If one isn't available,
you can convert a GGUF yourself using `llama.cpp`'s `quantize` tool — but for most
common models it exists.

---

## Why this matters for OpenClaw specifically

OpenClaw sends a lot of text to the model on every request. A lean context profile runs
around 9,000–10,000 characters per tool call — that's roughly 2,500–3,000 tokens of
prefill before the model generates a single word of response. A default unconfigured
profile can be 22,000+ characters.

At 0.33 tok/s (Q4_0 on CPU), 3,000 tokens of prefill alone takes 150 seconds. At
6.4 tok/s (Q4_K_M on CPU), it takes 8 seconds. The model hasn't even started
generating its response yet.

This is the hidden bottleneck that makes small models appear broken on CPU: it's not
that they can't reason about tool calls — it's that they run out of time before they
finish reading the prompt.

See also: [Context optimization](context-optimization.md)

---

## Further reading

- [llama.cpp quantization docs](https://github.com/ggerganov/llama.cpp/blob/master/docs/quantization.md)
- [k-quants PR and explanation](https://github.com/ggerganov/llama.cpp/pull/1684) — the
  original pull request that introduced K-quants with detailed methodology
- [GGUF format specification](https://github.com/ggerganov/ggml/blob/master/docs/gguf.md)

---

*Part of [SMEEP — Small Model Experimentation and Evaluation Project](README.md).*  
*Corrections and additional measurements welcome — [open a PR](../../CONTRIBUTING.md).*
