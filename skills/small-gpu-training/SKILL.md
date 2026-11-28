---
name: small-gpu-training
description: "How to fit and schedule training on a single 8 GB GPU - memory estimates, mixed precision, gradient accumulation and checkpointing, proxy experiments, and the workspace's job queue. Use when sizing a model or batch, hitting CUDA out-of-memory errors, writing a job file, or deciding what can run on this machine."
---

# Training on one 8 GB GPU

## 1. Estimate memory before launching

Rule of thumb for training with AdamW:

| What | Bytes per parameter |
|---|---|
| fp32 weights + gradients + Adam's two moments | 4 + 4 + 8 = **16** |
| mixed precision (bf16/fp16 compute, fp32 master weights) | about **16–18** |
| 8-bit Adam (bitsandbytes) | about **10** |

So 8 GB holds about 300–400 M parameters *before activations*. Activations
grow with batch × sequence length (or pixels) × width × depth, and usually
dominate. Practical limits on this card:

- CNNs and MLPs on MNIST/CIFAR: no problem at normal batch sizes.
- Transformers: about 125 M parameters with a modest batch and context; around
  350 M only with 8-bit Adam, gradient checkpointing and a small micro-batch.

**Measure, don't guess**: after a few steps, print
`torch.cuda.max_memory_allocated() / 2**30`. Set the job's `gpu_mem_gb` to
that plus 15%.

## 2. Ways to fit more

- **Mixed precision**: `torch.autocast("cuda", dtype=torch.bfloat16)` on GPUs
  that support bf16 (Ampere/RTX 30xx or newer). Otherwise fp16 with `torch.cuda.amp.GradScaler`.
- **Gradient accumulation**: micro-batch × steps = effective batch. Scale the
  loss by 1/steps, and step the optimiser and scheduler once per effective batch.
- **Activation checkpointing**: `torch.utils.checkpoint` on blocks costs about
  30% more compute for a large memory saving.
- Smaller evaluation batches, `torch.no_grad()` in evaluation, and log with
  `loss.item()` (not the tensor, which keeps the graph alive).
- `torch.backends.cuda.matmul.allow_tf32 = True`; `channels_last` for convnets.
- A memory leak shows as memory growing every step. Look for tensors with
  gradients kept in Python lists.

## 3. Out of memory

1. Halve the micro-batch and double the accumulation steps (the effective batch stays the same).
2. Turn on mixed precision, then checkpointing.
3. Shorten the sequence length or image size for proxy runs.
4. Record the measured peak in the job file, so the queue plans for it next time.

## 4. Proxy first, full scale once

Iterate on a proxy (fewer epochs, smaller width, a subset of the data) that
runs in under 10 minutes. Promote to full scale only the configurations that
win on the proxy, with fresh seeds (`ml-experiment-design`).

## 5. Use the job queue

Don't start GPU work directly while the queue is running. Queue it:

```json
{"id": "j-r031", "cmd": "python train.py --config configs/r031.yaml", "status": "queued",
 "agent": "gemini", "gpu_mem_gb": 3.5, "priority": 0, "run_id": "r031",
 "idea": "cosine-vs-step-lr", "log": "logs/j-r031.log"}
```

- The queue starts the job when `gpu_mem_gb` fits in the free memory, sets
  `CUDA_VISIBLE_DEVICES`, and updates the status (running → done or failed).
- `priority` is higher-first; leave it at 0 unless the human asked for something to go first.
- **Print progress at least every few minutes**: a running job whose log is
  silent for 10 minutes is flagged *stalled* in the human's inbox.
- Save checkpoints so long jobs can resume. Prefer jobs under about an hour each.
- Before queueing a large batch of jobs, check what is already queued and running
  (`jobs/`, the dashboard's Jobs page, `nvidia-smi`).

## 6. Data loading

Keep MNIST/CIFAR in memory. Memory-map large tokenised datasets (`np.memmap`).
Use `num_workers` > 0 and `pin_memory=True`. If GPU utilisation is low, the
data loader is the bottleneck.
