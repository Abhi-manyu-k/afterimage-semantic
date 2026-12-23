# What stays fixed when a language model keeps learning?

The first version classified requests using distances to 640 moving centers. If a center moved, the same request could receive a different label. The new version uses these centers when a class is first taught. It then writes the class scoring rule in the frozen transformer's original coordinate system. The centers keep moving to support future classes and next-token predictions.

**A fixed choice set stayed stable. Adding choices still caused mistakes.** The two experiments below separate those effects.

## Retention with the same 150 labels

We taught each class from the first five labeled validation examples after 1,000 unlabeled requests. Then we fed 14,000 additional unlabeled requests, with 116,540 token-by-token updates. At every 1,000-request boundary we compared all scores for 4,478 held-out requests, using identical cached frozen features.

| Method | Initially correct | Correct at end | Correct answers lost |
|---|---:|---:|---:|
| [Original moving features](results/drift.csv) | 2,859 | 2,983 | 145 |
| [Compiled classifier](results/stable_stream.csv) | 3,309 | 3,309 | **0** |

The new classifier reached 73.89%. A support-only linear control using the original input reached 73.07%. Rebuilding the old classifier with its original examples at the end gave 69.16%. Rebuilding the new classifier would give 76.02%, but this would require access to old labeled examples. The shipped stable checkpoint never performs that refresh. Its fixed old scores also prevent automatic corrections to old mistakes.

The next-token predictor still changed. Its final state matched all corresponding tensors from the previous online run, with [10,249/36,744 correct](results/stable_lm.csv). As before, individual token decisions can be forgotten. The [legacy audit](results/stable_legacy.csv) verified unchanged predictions on all 38,112 historical prefixes.

## When 77 new labels compete with the original 150

We enrolled five examples per new class from Banking77. All 227 outputs compete with no dataset identifier supplied at prediction time. The old 150 raw scores stay identical. Additional competitors can still win.

| Policy | Old correct answers lost out of 3,309 | Banking answers correct out of 3,050 |
|---|---:|---:|
| Highest score | 364 | 1,803 |
| Calibrated, no margin | 152 | 2,014 |
| Calibrated, 0.05 margin | 83 | 1,946 |
| **Calibrated, 0.10 margin, published** | **41** | **1,848** |
| Calibrated, 0.20 margin | 22 | 1,566 |
| Threshold chosen on test outcomes to force zero losses | 0 | 588 |

[Complete sweep](results/competition.csv) · [Four other support sets](results/robustness.csv) · [Uncalibrated split scores](results/joint.csv)

Calibration estimates whether a request resembles the newer examples more than the earlier examples. It uses their two means and the covariance of differences seen within learned groups. This adds one input-dependent offset to all new scores. The chosen margin favors retention and was selected after examining this test set. It improved both counts over uncalibrated competition in four further runs with disjoint support indices, losing 31–63 old answers. These repeats use the same test queries. The last row uses privileged information to diagnose the tradeoff. It cannot be deployed on unseen data.

The datasets have distinct annotation conventions and overlapping meanings. Even the exact name `exchange_rate` occurs twice. Banking labels are prefixed with `bank/` for display, and benchmark scoring preserves both IDs. A small input-style difference can help predict the dataset. This result cannot establish domain-independent retention. In a separate [same-dataset expansion](results/expansion.csv) from 50 to 100 to 150 classes in three random orders, the uncalibrated compiled model lost 264, 416 and 304 initially correct decisions to new competitors.

## Which knowledge transfers?

We tested two ways of using the same unsupervised stream. The **full** rule uses nearby learned centers to refine each class. The **portable** rule transfers an estimate of which embedding directions vary among similar requests. It avoids pulling a new class toward an old center. This matters when a new class has little in common with the original requests.

For the first two rows, each third of the 150 classes was completely excluded from its own dictionary training run. Classifiers still had to choose among all 150 labels. For the other rows, we trained a separate dictionary on 12,000 CLINC requests after removing both the banking and credit card domains. It saw no Banking77 training stream. These are distinct transfer runs from the 227-way expansion above.

| Evaluation | Frozen, whitened | Support only, two views | Shuffled groups | Portable | Full |
|---|---:|---:|---:|---:|---:|
| Withheld CLINC intents, 1 example | 45.47% | 46.03% | 48.82% | 49.42% | 46.29% |
| Withheld CLINC intents, 5 examples | 69.41% | 72.18% | 72.18% | 72.35% | 71.46% |
| Banking77, label names alone | 34.52% | 29.74% | 39.38% | 40.82% | 36.00% |
| Banking77, 1 example | 26.52% | 31.64% | 35.11% | 35.51% | 34.56% |
| Banking77, 5 examples | 54.36% | 68.49% | 68.33% | 69.44% | 67.80% |

[Summary with all controls](results/stable_summary.csv) · [Counts by fold](results/stable_transfer.csv)

Intent names alone means zero example utterances for those classes. We replace underscores with spaces and embed the names. One- and five-example tests use only the examples for scoring. The backbone may already know these concepts. Shuffling cluster assignments retains much of the gain, and sometimes wins. The one-view support-only control even reaches 73.07% on withheld CLINC five-shot queries. The evidence supports transfer of useful statistics, with limited evidence for a special role of the learned groups.

### New combinations with no direct examples

[compose.py](compose.py) defines six actions and six device types. Each fold hides 12 of 36 pairs and supplies three utterances per remaining pair. A least-squares model fits one vector per action and device from the visible pairs. It adds these vectors to estimate each absent pair. Each test phrase uses a separate wording. The action and object indices are given during learning. This test assumes an additive structure and measures how well it works on a small hand-built grid.

Across 144 queries scored against all 36 choices, portable transfer recovered **76** pairs, versus 67 for two-view support only, 57 for frozen centered features and 2 after shuffling the factor assignments. Competing against the original 150 intents too reduced portable recovery to 48, below support-only at 53. [Composition results](results/composition.csv)

## Implementation and limits

* The backbone is SmolLM2-135M-Instruct, unchanged from the first release. One view uses the original request. A second removes a fixed stoplist and normalizes spelling case. Query coordinates normalize the original embedding plus half the second embedding. This costs an additional encoding. The causal word predictor uses only the original prefix.
* [Stable.observe](stable.py) estimates within-cluster covariance from one block at a time, retaining 72 principal directions and an isotropic remainder. The shuffled control permutes assignments before computing residuals. The portable rule mixes the estimate with support covariance, using 60% stream weight with a single example and 30% with multiple examples. The full five-shot rule uses within-class support covariance and a confidence-weighted prototype correction.
* For a support mean μ, symmetric whitening matrix P, unit class direction h and scalar scale r, the stored vector is w = Ph/r with bias −μᵀw. Inference computes qᵀw plus the bias. No term in an existing row depends on the evolving dictionary. Classifiers operate on fixed coordinates, without storing old support text. A known enrollment boundary is required. The demo supports one additional cohort of 2–77 classes.
* The allocated adapter has **1,882,305 tensor bytes**, down from 1,883,984. This includes all 227 scoring rows, fixed UTF-8 name slots, the noise estimate, calibration and counters. The optional entire historical stack uses 7,690,701 bytes. Working memory, file headers, the frozen LM, evaluator caches and alternate checkpoints are outside this count. There is no unlimited capacity guarantee.
* This is exploratory. Validation informed feature and regularization choices. The portable covariance mix and competition calibration were explored after inspecting results. No result here establishes general immunity to forgetting or the discovery of concepts unknown to the pretrained backbone.

## Data

The external test uses [Banking77 by PolyAI](https://github.com/PolyAI-LDN/task-specific-datasets/tree/57ec275d8078af65b7731c2a98be812d844a6d6b/banking_data), described in [Casanueva et al., Efficient Intent Detection with Dual Sentence Encoders](https://arxiv.org/abs/2003.04807), under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The expanded adapter contains derived class vectors and prefixed label names. We exclude normalized test duplicates of Banking77 or CLINC training strings, leaving 3,050 queries. [CLINC150](https://github.com/clinc/oos-eval) supplies the original 150 intents. The synthetic grid is included in source. Raw third-party corpora stay local.
