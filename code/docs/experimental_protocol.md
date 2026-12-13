# Experimental protocol

## Questions and comparisons

We ask whether changing the prompt changes bin choices, whether a longer search transfers to validation and how much evaluation the screen saves at the risk of missing better rules. One step is one request for a candidate, including repeated or invalid responses. A lower bin count is better.

| Arm | Prompt | Screening after exact-source lookup |
| --- | --- | --- |
| A | Basic | Off |
| B | Mechanism | Off |
| C | Basic | 32 + 96 probes |
| D | Mechanism | 32 + 96 probes |

The basic prompt requests one scoring function. The mechanism prompt asks for a brief strategy, a condition that can change the preferred bin and a possible benefit or failure. Both receive measured search feedback. Only the current item and feasible residual capacities are available to the scorer.

Each arm uses seeds 101, 202 and 303. The [60-step study](../evidence/protocol-60.json) has 720 requests. The [200-step extension](../evidence/protocol-200.json) starts separately and has 2,400. Both use DeepSeek Flash with thinking disabled, temperature 0.8 and a 1,024-token output limit. The model alias does not establish an immutable backend. The archived requests support deterministic local checks even when new responses differ.

## Splits and access

The synthetic sequences each contain 500 independent integer draws from 20 through 80 inclusive, with capacity 100. Each instance uses its own Python random seed. The generator rejects repeated capacity and ordered-item content across synthetic splits. The [manifest](../data/manifest.json) records the file and content hashes.

| Split | Instances | First seed | Permitted use |
| --- | ---: | ---: | --- |
| Development | 10 | 2026101800 | Collect potential probe states |
| Search | 30 | 2026102800 | Score rules, form parents, rank the shortlist and compare audits |
| Validation | 10 | 2026103800 | Select among the five shortlisted rules |
| Synthetic Test | 30 | 2026104800 | Evaluate the sealed 60-step selections |
| OR3 | 20 | Upstream order | Evaluate the same selections on capacity 150 and 500 items per sequence |

The OR3 extractor checks the upstream notebook and its source manifest, reads a literal assignment and preserves instance and item order. The public data directory omits the held-out files. Only the 60-step study reports final results here. An earlier model trial used these benchmarks, so the project had prior exposure to them. The longer study stops at validation.

## Search, scoring and ties

The simulator filters infeasible bins and opens a new bin only if none fits. It chooses the largest score and breaks ties by earliest bin opening. FF gives equal scores. BF maximizes the negative residual after placement. For a fixed item, a strictly decreasing transformation of remaining capacity preserves the BF order.

Each run starts four islands with FF and BF. Parent sampling favors lower mean bin counts across clusters and shorter sources within clusters. Database temperature is 1. Every 50 requests the weaker half of the islands restart from surviving rules. The exact cache, historical measurements and disabled fingerprints survive a reset. Search and validation each use a 30-second limit per evaluated program. Each final method has a 30-second budget per split.

Rank measured rules, including the two seeds, by mean search bins, source length and source digest, all ascending. Validate the first five. Choose the lowest validation mean, then lowest search mean, shortest source and lowest digest. Invalid validation runs are excluded. If all five fail, the live runner evaluates both seed rules as fallbacks. A failed final instance leaves the method's split mean undefined and never triggers reselection.

For the budget comparison, reconstruct the shortlist at step 60 of each **long** run and repeat selection at step 200. Count a gain only for a strict decrease. Search compares the best search means available at each cutoff. Validation compares the selected programs. D/202 already had its winner at request 26. D/101 found its winner at request 70. This explains why two long runs beat BF on validation but only one improved after step 60.

## Behavioral screening and audits

1. Collect distinct states with at least two feasible bins from development FF and BF trajectories. The generator can add Worst Fit if needed. Sample 128 of the 3,536 available states with seed 2026105800. Keep their order fixed.
2. Reuse an exact source only when its search context and source text already have a successful measurement. The text cache is available in all arms.
3. For a new source in C or D, compare the first 32 chosen indices with the representative index. A missing prefix leads to full evaluation. On a prefix hit compare the remaining 96 choices. When registering a successful new representative, compute any missing tail. A probe error leads to a search evaluation attempt.
4. Always evaluate a new source that matches the complete BF fingerprint. An exact text hit has already been handled. A disabled fingerprint also bypasses skipping.
5. For any other complete match, use a separate random stream seeded with the run seed plus 1,000,003. Audit with probability 0.10. Otherwise record a skip and leave the candidate without a search score. A later copy may therefore be skipped again.
6. Compare successful audits with their original representatives. Any difference in the ordered count vector **or** the assignment traces disables the complete fingerprint for the rest of that run. Failed audits remain recorded as errors.

A fingerprint covers a finite set of states. Even matching every search assignment establishes agreement only on those 30 instances. Trace fractions divide matching measurements by all successful candidate measurements, including audits and excluding FF/BF initialization, cache hits, skips and errors. An identical count vector alone does not establish a trace match.

## Freezing, sealing and replay

The freeze binds plan, public settings, exact CPython version, the 15 core sources and data checksums to a protocol ID. The loader checks non-held-out files and reads benchmark hashes from the manifest. Sealing verifies all 12 completed runs, event order, prompt and response consistency, shortlist and selection records. It binds the winners and evidence file hashes to a seal ID. Neither step reads benchmark items.

For a new study, formal evaluation verifies the seal and creates an exclusive study-level claim before reading the benchmarks. The claim survives interruptions. Reproduction of the published numbers uses the existing winners and checksums without creating a new claim. Checksums detect changes to the supplied files but cannot establish who previously inspected a benchmark.

The probe ablation fixes proposal order for six C/D streams. Each policy starts with a fresh cache and audit sequence. Off retains text caching. The 32-state policy uses the published prefix as its full signature. Both screens protect BF on their own states. A better skip is a proposal whose total search bin count under Off is below that of the representative at the time of skipping. Repeated events count separately. A worse run has a higher best search mean than Off. The counterfactual scores never enter a screened policy. A live change in screening could change later parents and proposals.

## Time and cost

The [60-step records](../evidence/search-60.json) report 495.4 seconds and CNY 1.737510 in estimated token use. The [200-step records](../evidence/search-200.json) report 1,868.2 seconds and CNY 6.330474. These estimates use the frozen rates of CNY 2 per million input and CNY 8 per million output tokens. They are estimates under the study settings.

The two completed studies contain 3,120 responses. The [recovery record](../evidence/credential-recovery.json) records four excluded requests and the [extension record](../evidence/extension-200.json) carries forward 732 attempts before the final 2,400 slots. The prior reservation balance of CNY 2.015862 less the 60-step token estimate leaves CNY 0.278352 for 12 attempts outside the completed studies. Adding that balance to CNY 8.067984 in reported usage gives CNY 8.346336 accounted against the CNY 100 ceiling. The cumulative request caps were 724 and 3,132. The ledger reserves before sending and keeps unknown charges reserved.

Run-level inclusive times cover generation, screening, full evaluation, audits, validation and allocated setup. Common setup is shared across runs and probe construction across screened runs. Four arms can overlap. Summing their times would overstate elapsed study time. Offline replay reports process CPU time per policy, including the seed evaluations. Probe construction is separate. The replay excludes generation, validation and the later comparison of skipped rules.
