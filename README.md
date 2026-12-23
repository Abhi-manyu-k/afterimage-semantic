# Afterimage Semantic

**Decisions across the original 150 intents stayed stable through 116,540 online word updates.** The classifier scored 73.89% at the start and end. All 3,309 initially correct answers stayed correct. After adding 77 new choices, 41 old answers switched to a competing label. The adapter stayed at 1,882,305 tensor bytes, including all 227 label slots.

The new design learns which features vary within similar requests. It uses that information to teach fresh classes, then stores their scoring rules in fixed language-model coordinates. [Results, tradeoffs and negative controls](STABILITY.md) · [Reproduction guide](AUDIT.md) · [Original experiment](#original-experiment)

## Run the new version

Use Python 3.11 and curl. The tests use the published adapters offline. The demo needs the base model downloaded once.

```sh
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python download.py
python live.py --weights weights/stable.safetensors "I lost my wallet and need to freeze my card"
python live.py --weights weights/expanded.safetensors "Where is my new card?"
python enroll.py examples.json local/sky.safetensors
python live.py --weights local/sky.safetensors "How do I remove fingerprints from the lens?"
printf 'the sky is clear tonight\nwe need to clean the telescope\n' | python adapt.py --weights local/sky.safetensors local/later.safetensors
python live.py --weights local/later.safetensors "My telescope won't track Polaris"
```

[examples.json](examples.json) adds two intents. For custom classes, supply 2–77 new names, each up to 64 UTF-8 bytes, with equal numbers of 1–20 short examples. Start from the 150-class stable adapter. The expanded adapter already uses every slot. Commands that write checkpoints expect fresh output paths. The original CLI defaults remain available for reproducing the first experiment.

## Original experiment

Can one fixed-size layer learn patterns from unlabeled requests, use them to predict words, and reuse them to recognize an intent from a single example?

**Yes for new wording in familiar categories. We still saw forgetting.** A frozen [SmolLM2-135M-Instruct](https://huggingface.co/HuggingFaceTB/SmolLM2-135M-Instruct) plus a small adaptive layer beat a matched normalization baseline on [CLINC150](https://aclanthology.org/D19-1131/). The advantage reversed when entire categories were absent from the unlabeled stream.

This is a local CPU experiment. It includes trained weights, a raw-text learning command, controls, negative results, and [instructions for independent replication](AUDIT.md).

### Try the original adapter

Use Python 3.11 and curl. These commands download the frozen model and the public request dataset, checking file hashes. The unit tests work without these downloads.

```sh
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python download.py
python live.py "I lost my wallet and need to freeze my card"
printf 'could you check my balance\nwhere is the nearest train station\n' | python adapt.py local/continued.safetensors
python live.py --weights local/continued.safetensors "how much money is in my account"
```

The demo shows three candidate intents and one next token. It is a predictor, with no chat fine-tuning in this experiment. The public checkpoint contains only the new layer. The optional reconstruction adds the old model and the decision table locally.

## What transferred?

The dictionary saw 15,000 requests without category labels. Afterward, a separate readout got one or five labeled validation examples for each of 150 intents. The test removes 22 requests matching normalized training or validation strings. All methods use the same examples. Higher is better.

| Representation | One example | Five examples | One example, no shared content words |
|---|---:|---:|---:|
| Unigram counts | 26.2% | 43.6% | 4.7% |
| Frozen, centered | 33.5% | 54.7% | 13.9% |
| Frozen, partially whitened | 39.5% | 64.7% | 14.7% |
| Whitening + random directions | 39.1% | 62.8% | 14.4% |
| Whitening + first 640 examples | 42.5% | 62.9% | 20.5% |
| Learned prototype activations alone | 48.5% | 65.0% | 27.0% |
| **Whitening + learned activations** | **50.7%** | **69.2%** | **26.9%** |

The last column uses 1,566 of 4,478 test requests. We removed common function words and required zero word overlap with the correct intent's support example. The training stream can still contain related words and paraphrases. [All counts](results/transfer.csv)

* **Sensitivity to examples.** Over 24 new one-shot support draws, accuracy averaged 54.0% versus 42.8% for whitening. These draws share a test set and a trained model. [Support draws](results/supports.csv)
* **Combining requests.** We joined two different test intents in a single string. The five-shot model recovered both labels in its top two for 100/512 pairs, compared with 82/512 for whitening. This is a weak result on a synthetic test. [Pair scores](results/transfer.csv)
* **Entirely unseen intents.** In three separate experiments, we withheld 50 categories from dictionary learning and tested just those categories against all 150 choices. One-shot accuracy dropped to 39.6% versus 45.5% for whitening. Five-shot accuracy was 58.7% versus 69.4%. This limits the claim to reuse within the sampled domain. [Held-out categories](results/unseen.csv)
* **Semantic forgetting.** We froze a five-shot classifier after the first 1,000 requests. Its correct answers rose from 2,859 to 2,983, but **145 previously correct answers became wrong** and 269 improved. [Drift](results/drift.csv)

## Does the language model benefit?

We warmed up on 8,336 next-token targets, then made **116,540 individual predict-before-write updates**. Each update changes sparse word statistics. The 640 prototype directions update every 1,000 requests. The backbone stays frozen. No task IDs enter the learner. The 38,112 targets from the older checkpoint were a separate batch fit.

| New layer on 36,744 test positions | Top-1 accuracy | Perplexity |
|---|---:|---:|
| Frozen language model | 20.69% | 165.15 |
| Global word adjustment | 23.36% | 147.38 |
| Learned routes linked to wrong word statistics | 23.37% | 147.39 |
| Random routes with trained word statistics | 27.33% | 129.26 |
| Fixed initial example directions with trained word statistics | 27.68% | 128.01 |
| **Learned routes and word statistics** | **27.89%** | **127.13** |

[Learned](results/test_learned.csv) · [Fixed](results/test_fixed.csv) · [Random](results/test_random.csv)

The strongest fixed control came within **80 tokens** of the adaptive dictionary. Much of the gain comes from conditioning word counts on frozen features. A large difference from scrambled routes alone would overstate what learning the concepts contributes. These are exploratory single-stream comparisons.

## What survived?

The old checkpoint consumed 7,699,592 bytes. We stored its symmetric projections once per triangle, preserving all values. This freed 2,059,200 bytes. The new layer uses 1,883,984 bytes, including its five-shot readout. An optional 168,004-byte decision table brings the total to **7,692,380 persistent tensor bytes**. This measures the adapter, excluding the fixed backbone, tokenizer, label names, file headers, working memory, and offline evaluation caches. [Budget](results/budget.csv)

* The old filter routes familiar prefixes to frozen parameters. **All 38,112 old predictions were unchanged**, including 60 errors from conflicting continuations. The old path deliberately memorizes text. [Repacking check](results/legacy.csv)
* The adaptive language layer alone lost **524 of 2,929** correct warm-up predictions and gained 173. [Online trajectory](results/online_learned.csv)
* A separate table locks the chosen rank for a fingerprint of the frozen model's top three suggestions after a successful prediction. It retained **30,014/30,014** initially correct online decisions and **2,698/2,698** warm-up decisions on the same cached prefixes. It changed which predictions succeeded in the first place. It can preserve a mistake for a different context, fill up, or collide.
* With legacy routing, this lock reduced held-out accuracy from **27.89% to 25.31%**, helping 736 positions and harming 1,685. Its exact retention is a property of a finite lookup table. It offers no guarantee for paraphrases or future data. [Costs](results/guard.csv)

## Novelty and provenance

The experiment combines familiar ideas. Prior work covers [whitening sentence representations](https://arxiv.org/abs/2103.15316), [continuous neural caches](https://arxiv.org/abs/1612.04426), [prototype-based continual intent discovery](https://arxiv.org/abs/2310.10184), [random projections for continual learning](https://arxiv.org/abs/2307.02251) and [discrete lifelong model edits](https://arxiv.org/abs/2211.11031). The specific experiment shares a learned dictionary between sparse word corrections and a few-shot semantic readout, while repacking an older adapter under the same byte ceiling. We have no evidence of priority for an algorithm or a general solution to catastrophic forgetting.

The [CLINC source](https://github.com/clinc/oos-eval) supplies requests and intent names. The optional [WikiText-2](https://huggingface.co/datasets/Salesforce/wikitext) experiment includes three original short stories. Raw datasets, base weights, and the text-reconstructing legacy checkpoint are excluded. Consult upstream terms for those materials. No repository license has been selected.
