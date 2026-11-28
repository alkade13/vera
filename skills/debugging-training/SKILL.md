---
name: debugging-training
description: "A step-by-step checklist for training runs that don't learn, diverge, produce NaNs, or give suspiciously good or bad numbers (PyTorch). Use when a loss curve looks wrong, a run underperforms a known baseline, a job crashes with NaN or OOM, or before trusting a surprising result."
---

# Debugging training

Work through these in order. Most bugs are in the data or the training loop,
not the model. Write what you found as a notebook entry with kind
`observation` so no one repeats the hunt.

## 1. Look at the data

- Plot a batch with its labels. Are the labels right, and aligned with the inputs?
- Check the normalisation: compute the mean and std of a batch after preprocessing.
- Check the class balance and that shuffling happens on train.
- Check for leakage: duplicates across splits, augmentation applied to
  validation, normalisation statistics computed on all the data.

## 2. Sanity checks that take a minute

- **Initial loss**: with cross-entropy and C classes, the loss at init should be
  about ln C (MNIST and CIFAR-10: about 2.30). Much higher means the logits are scaled wrong.
- **Overfit one batch**: train on 1 batch (or 10 examples) until the loss is
  about 0. If it can't, there is a bug in the model, loss or optimiser step.
- **Gradient flow**: print gradient norms per layer after one step. Zeros mean
  something is detached, frozen, or `requires_grad=False`.

## 3. Learning rate

- Run an LR range test: increase the LR exponentially over a few hundred steps
  and plot the loss against the LR. Use about one tenth of the LR where the loss
  starts to blow up.
- A loss that is flat from the start usually means the LR is too low or there's
  a bug. Spikes mean the LR is too high, there's a bad batch, or warmup is missing.

## 4. The usual bugs

- `model.train()` / `model.eval()` mix-ups (dropout, BatchNorm).
- `optimizer.zero_grad()` missing, or called after `backward()`.
- `CrossEntropyLoss` given probabilities instead of logits, or softmax over the wrong dimension.
- Shape broadcasting, such as (N, 1) vs (N,) in losses, silently producing an N × N matrix.
- LR scheduler stepped per epoch when it was built per step, or the other way round.
- Weight decay applied to biases and norm layers; BatchNorm with batch size 1.
- Tensors on the wrong device, or data loaded as integers and divided with
  integer division.
- An evaluation metric computed incorrectly (check it against a library implementation).

## 5. NaN and Inf

- Find the first bad step: log `loss.isfinite()`. Turn on
  `torch.autograd.set_detect_anomaly(True)` only for a short repro, because it is slow.
- Usual causes: LR too high, `log(0)`, division by zero, fp16 overflow.
- Mixed precision: prefer bf16 where the GPU supports it. With fp16, use
  `torch.cuda.amp.GradScaler`. Adam's eps of 1e-8 can underflow in pure fp16.
- Clip gradients (`clip_grad_norm_`, e.g. at 1.0) and log the norm before clipping.

## 6. Read the curves

| Pattern | Likely cause |
|---|---|
| train ↓, val ↑ | overfitting: regularise, add data, or stop early |
| both flat | LR far too low, or a bug (go back to section 2) |
| val better than train | dropout or augmentation active on train only (normal), or leakage |
| sudden spikes | LR too high, no warmup, bad samples, fp16 overflow |
| slowly creeping divergence | missing LR decay, or a weight-decay / LR interaction |

## 7. Surprisingly good results are bugs until proven otherwise

Check for test-set leakage, evaluation on the training set, a metric bug, or a
lucky seed. Re-run with new seeds and an independent evaluation script before
reporting.

## 8. Reproducibility

Seed `random`, `numpy` and `torch` (and the DataLoader workers). Log the commit
and config. When a result can't be reproduced, diff the configs of the two runs first
(Results → Compare configs).
