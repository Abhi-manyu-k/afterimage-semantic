# Independent audit guide

Try to falsify three claims. Does the dictionary improve recognition beyond whitening and frozen examples? Do adaptive routes beat fixed routes on future tokens? What exactly does the guard preserve, and at what cost?

## Rebuild

The reference run used Python 3.11.7, macOS CPU, three Torch threads and the versions in requirements.txt. Use a fresh clone and fresh local directory. Budget several GB of disk and RAM for the frozen model, cached activations and temporary matrices. Set AFTERIMAGE_RESULTS to keep the reference CSVs intact.

```sh
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
export AFTERIMAGE_RESULTS="$PWD/local/results"
python download.py --data
python features.py
python prefixes.py
python experiment.py
python score_lm.py
python transfer.py
python supports.py
python drift.py
python online.py learned
python online.py fixed
python online.py random
python corpus.py
python legacy_audit.py
python routing.py
python protect.py
for file in local/results/*.csv; do diff "results/$(basename "$file")" "$file"; done
python live.py --weights local/protected.safetensors "The clockmaker hid a violet compass"
```

The commands through the three online runs reproduce the new layer independently of WikiText. The last four scripts from corpus.py through protect.py test the historical adapter and the table. The historical fit uses 2,600 AdamW steps. Matrix kernels, tied top-k scores and tiny FP16 differences may change the result. A failed capacity or retention assertion deserves investigation. Record it before changing seeds. The original rebuilt historical checkpoint matched the starting checkpoint tensor by tensor locally.

The public weights are the result of online.py learned. Compare them to a rerun with the following command.

```sh
python - <<'PY'
from safetensors.torch import load_file
import torch
a,b=map(load_file,('weights/online.safetensors','local/online.safetensors'))
assert a.keys()==b.keys()
print("Differing tensors", [k for k in a if not torch.equal(a[k],b[k])])
PY
```

The reference semantic file has SHA-256 digest `10342bfeaf22c9d8188cc4c941d5fbb1382f7a14cd5c0484369c633ae58f5ddb`. Use a new AFTERIMAGE_WORK directory when changing the corpus, order, model or feature extraction. Precomputed features are reused by filename. AFTERIMAGE_BASE overrides the base model directory. Use the same environment variables for every stage.

## Leakage and controls

1. Inspect features.py and prefixes.py. CLINC in-scope splits are 15,000/3,000/4,500. Only request strings reach the unsupervised learner. An offline cache contains the whole stream for comparability across methods. Causal hidden states and frozen logits at position i predict token i+1. Requests reset context and the first token of each is unscored. The training order uses seed 307. The mixed stream is easier than disjoint topic blocks.
2. Experiment.py builds a batch reference, with dictionary updates before writing that block's tokens. Its language.csv and stream.csv describe the batch version. For the main chronology use online_learned.csv and test_learned.csv. After warm-up, online.py holds the dictionary constant through each block. It records each choice before applying that target's update. The dictionary then sees completed requests. The readout is copied only after all writes. Neither test labels nor the old adapter train the new routes.
3. The feature mix uses normalized averages from the embedding layer and layers 8 and 16 with weights 0.35, 0.4 and 1. Partial whitening raises regularized covariance eigenvalues to power −0.25. We explored layer combinations, whitening and temperature on validation examples. Broad choices benefited from category labels on validation. The test set has since been examined repeatedly. Use a fresh dataset for confirmatory work.
4. Soft competition adjusts four of 640 directions per request. A concept stores at most 64 candidate token IDs and positive and expected counts. Gold counts and frozen top-16 probabilities supply the evidence. The word head combines a global log ratio with a route-weighted local log ratio. Accuracy is top-16 reranking. Perplexity accounts for all other logits using the full frozen partition function. The global control uses the same fixed scale as the full head. Alternative global scales appear on validation in language.csv. FP16 counters can lose small increments and eventually saturate.
5. The intent readout combines whitened embeddings with square roots of softmax prototype scores. Compare to the nearest normalized class mean from the first one or five validation examples. The candidate labels are known. The no-overlap subset uses a fixed English stoplist, no stemming, and the correct class support alone. No test labels influence the classifier. In drift.py only the diagnostic split construction uses train labels to exclude classes. The three folds use alphabetically sorted class index modulo three. Test categories are absent from each corresponding stream, but still have labeled support. The backbone may have encountered benchmark material in pretraining.
6. For exact retention, inspect legacy_audit.py, routing.py and protect.py. The original examples are 397 WikiText fragments and three short stories. The old filter runs on token prefixes of length at least three. There were 29 legacy activations on new test positions. The guard has 42,001 preallocated slots with a 28-bit key and 4-bit rank. It occupied 13,601. The guard's output never feeds the word-count updates, so the script can process recorded proposals in chronological order. Warm-up scores start after the first batch. All 116,540 subsequent proposals precede their own writes. The final replay tests identical cached inputs. Fresh tokenization or numerical jitter could change which candidates match.
7. The byte ceiling counts persistent adapter tensors, including empty slots and the readout. Inference reconstructs a temporary symmetric matrix on legacy reads. Measurement logs, original examples, caches and intermediate checkpoints on disk grow with the experiment. The raw-stream adapt.py command only needs the public semantic checkpoint and the base model. It buffers at most 1,000 bounded requests, updates the dictionary at block boundaries, keeps the intent head fixed and writes a new checkpoint. The guard is optional and separate. No indefinite capacity claim follows.

## Stronger audit

Repeat with new stream orders and blocked domains. Compare against a stronger sentence encoder, more bag-of-words baselines, and random routes over multiple seeds. Match compute and memory. Check how often a locked region sees conflicting gold tokens. Measure general language ability on unrelated fresh text before and after the full adapter. Publish all losses, including forgotten examples that an aggregate gain can hide.

## Replicate the fixed-coordinate experiment

This extension uses the same base weights, CLINC data, environment variables and Python dependencies. See [the results and interpretation](STABILITY.md). Start a new environment as above. If you already built features and prefixes for the original experiment, skip the first three commands. The contrast script fetches pinned Banking77 data and the transfer evaluation fetches the CLINC domain mapping. Both verify file digests.

```sh
python download.py
python features.py
python prefixes.py
python contrast.py
python stable_run.py
python stable_eval.py
python expansion.py
python competition.py
python robustness.py
python compose.py
cmp weights/stable.safetensors local/stable.safetensors
cmp weights/expanded.safetensors local/expanded.safetensors
```

Use the default local work path for those comparisons, or substitute AFTERIMAGE_WORK. For the check against all old prefixes, also run the original rebuild through protect.py, then run `python stable_legacy.py`. Compare the full set of CSVs only after both runs. Cache files are evaluator inputs. The public demo only needs the LM and one adapter.

* **Stability.** Check that every logit in stable_run.py matches the initial evaluation at all 15 checkpoints, the dictionary actually changes, and all word parameters match the original run. The older online weights are used for verification only. The script starts from a fresh learner.
* **Transfer.** In stable_eval.py, look for train labels used only to exclude categories. The first 1 or 5 validation examples per class teach the CLINC readout. Banking uses the first 1 or 5 training examples per class. In name-only runs no labeled example enters the classifier. The shuffled control preserves cluster sizes, and the support-only controls remove stream information. Compare all columns in stable_summary.csv, including the original-view raw baseline.
* **Expansion.** The saved expanded adapter adds 77 classes from Banking77 to the full 150-class CLINC model. This model has seen CLINC banking topics. The stricter transfer-only model omits both finance domains and is evaluated separately. For calibration, let d be the difference of the two cohort means and C the learned residual covariance. The adjustment for new classes is 0.25 times the projection of the centered query onto (C + 0.5 I)⁻¹d, normalized by the projection of d, minus 0.10. competition.py reports other offsets and a test-informed zero-loss diagnostic. robustness.py repeats the calculation on each of the next four groups of five support examples per label. In expansion.py the three within-CLINC cohort orders are evaluated without the two-cohort correction.
* **Synthesis.** Check that synthesize() in compose.py only receives observed cells and an explicit factor matrix. No held-out support vector enters the fit. There are 12 missing pairs and four evaluation phrases per fold. Verify both the 36-way and the 186-way results.
* **Suggested independent checks.** Use a genuinely new dataset and report performance before any threshold changes. Replace natural intent names with opaque IDs. Break the correlation between corpus style and label cohort. Repeat with new support sets and stream orders. Count displaced answers even if overall accuracy rises.
