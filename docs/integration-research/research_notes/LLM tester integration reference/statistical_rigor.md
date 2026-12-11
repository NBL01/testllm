# Statistical rigor for comparing LLM eval runs (small task-specific sets, k repeats)

Research date: 2026-12-11. Context checked in this repo:
- `src/llm_reliability_analytics/analytics/reliability.py`: `wilson_interval(passed, total)` is applied to **attempts** (cases x repeats), and the code calls `total_test_cases` "Attempts (cases x repeats)".
- `src/llm_reliability_analytics/api/internal.py`: `_case_changes` labels a case "improved" or "regressed" when its passed-attempt count moves. `mcnemar_exact(improved, regressed)` is a two-sided exact binomial test on those counts.

Simulation numbers below are marked **[own simulation]**. They come from scripts run for these notes, not from a published source. Setup: item logit ~ N(0.5, 1.8), k = 3, 1000–4000 replications, alpha 0.05.

## 1. Published guidance on eval noise (Miller 2024, Madaan 2024, nondeterminism)

### Takeaway
Miller (Anthropic, Nov 2024) is the reference to follow. Treat questions as the unit of sampling. Average the k repeats within each question, use clustered SEs when questions are grouped, compare models on question-level paired differences, and size the eval with power analysis. Never pool the k·n attempts as if they were independent. Temperature-0 runs are not deterministic in practice, so repeats are needed even at T = 0.

### Cited Findings
- Miller, "Adding Error Bars to Evals: A Statistical Approach to Language Model Evaluations", arXiv 2411.00640, 1 Nov 2024. It makes five recommendations: (1) compute SEs of the mean using the CLT; (2) use clustered SEs when questions come in related groups; (3) reduce variance by resampling answers and by using next-token probabilities; (4) compare two models with inference on question-level paired differences; (5) use power analysis to check whether an eval can test the hypothesis. — [arXiv 2411.00640](https://arxiv.org/html/2411.00640)
- Clustered SE (Eq. 4): `SE_clustered = sqrt( SE_CLT^2 + (1/n^2) * Σ_c Σ_i Σ_{j≠i} (s_{i,c} − s̄)(s_{j,c} − s̄) )`. — [arXiv 2411.00640](https://arxiv.org/html/2411.00640)
- Paired SE (Eq. 7): `SE_{A−B,paired} = sqrt( [ (1/(n−1)) Σ_i (s_{A−B,i} − s̄_{A−B})^2 ] / n )`. Paired clustered SE (Eq. 8): `(1/n) * sqrt( Σ_c Σ_i Σ_j (d_{i,c} − d̄)(d_{j,c} − d̄) )`. — [arXiv 2411.00640](https://arxiv.org/html/2411.00640)
- Resampling: if each question's score is the mean of K answers, its conditional variance becomes `σ_i^2 / K`. Pooling SEs across all K·N answers is "inconsistent" because answers to the same question are not independent. Once `E[σ_i^2]/K ≪ Var(x)`, raising K further barely changes the SE. In the paper's example, K = 1→2 cuts total variance by 1/3, K = 4 by 1/2 and K = 6 by 5/9, with an upper limit of 2/3. — [arXiv 2411.00640](https://arxiv.org/html/2411.00640)
- "Paired differences represent a 'free' reduction in estimator variance when comparing two models." The illustrative correlations are 0.50, 0.64 and 0.37. They are fictional, and the paper reports no correlation measured between real model pairs. — [arXiv 2411.00640](https://arxiv.org/html/2411.00640)
- The paper says sampling temperature should not be lowered to reduce score variance. It gives the Bernoulli SE `sqrt(s̄(1−s̄)/n)` for binary scores, reports CIs as ±1.96·SE, and says new evals "should contain at least 1,000 questions". HumanEval (164 questions) has SE ≈ 3%. — [arXiv 2411.00640](https://arxiv.org/html/2411.00640)
- Power (Eq. 9): `n = (z_{α/2} + z_β)^2 · (ω^2 + σ_A^2/K_A + σ_B^2/K_B) / δ^2`. Here ω² is the variance of the true per-question paired difference and σ² is the within-question variance. Example: ω² = 1/9, α = 0.05, 80% power and δ = 0.03 need about 969 questions. With n = 198, raising K from 1 to 10 cuts the minimum detectable effect from 13.2% to 7.5%. — [arXiv 2411.00640](https://arxiv.org/html/2411.00640)
- Madaan, Singh, Schaeffer, Poulton, Koyejo, Stenetorp, Narang, Hupkes, "Quantifying Variance in Evaluation Benchmarks", arXiv 2406.10229, Jun 2024. It measures seed variance and monotonicity across many models and finds that reframing multiple choice as completion lowers variance for ~7B models. IRT and item-analysis methods "struggled to meaningfully reduce variance". Its recommendation is to account for variance when comparing models. — [arXiv 2406.10229](https://arxiv.org/abs/2406.10229)
- Thinking Machines (Horace He et al., 10 Sep 2025), "Defeating Nondeterminism in LLM Inference". Temperature-0 nondeterminism comes mainly from kernels that are not batch-invariant, so server load changes the numerics. In their test, 1,000 T = 0 completions from Qwen3-235B-A22B-Instruct-2507 gave **80 unique outputs**, which first diverged at token 103. Batch-invariant kernels made all 1,000 identical, at a cost of 26 s → 42 s (about 1.6x) on vLLM with Qwen3-8B. — [Thinking Machines blog](https://thinkingmachines.ai/blog/defeating-nondeterminism-in-llm-inference/)
- Kotawala, "Resolution Diagnostics for Paired LLM Evaluation", arXiv 2605.30315 (May 2026, ICML 2026 Hypothesis Testing Workshop). At alpha 0.05 and power 0.8, 11 of 40 Open LLM Leaderboard v1 comparisons and 4 of 9 adjacent MMLU-Pro top-10 pairs are unresolved, rising to 6 of 9 with subject clustering. The common shortcut "unpaired Cohen's h times (1 − ρ)" is off by about 2x in close comparisons, and Cohen 1988, G*Power and R `pwr` inherit the error when users apply that adjustment. — [arXiv 2605.30315](https://arxiv.org/abs/2605.30315)

### Inferences
- **Repo defect.** `wilson_interval(passed, total)` over attempts treats the 3 attempts per case as independent, which is the pooling Miller calls inconsistent. **[own simulation]** For n = 30 cases with k = 3 and heterogeneous difficulty, the "95%" Wilson-on-attempts interval covered the true mean pass rate **87.9%** of the time (86.0% at n = 60). The item-level t-interval on per-case means `m_i = c_i/k` covered **94.9%** (94.5%). The fix: report the pass rate as `m̄ = mean_i(c_i/k)` with `SE = sd(m_i)/sqrt(n)` and a t-critical value with n−1 df (Miller Eq. 7 applied to one run), or bootstrap over cases.
- The under-coverage assumes the super-population estimand, i.e. "how would this model do on more cases like these". If the estimand is only the fixed set of cases, the attempt-level Bernoulli variance overstates the true variance `Σ p_i(1−p_i)/(k n^2)`. Miller frames questions as drawn from a super-population, so prefer the clustered interval. That is also the right question for "will this prompt/model work in production".
- With k = 3 and binary pass/fail outcomes, `σ_i^2 = p_i(1−p_i) ≤ 0.25`. The within-case term `σ^2/k` is then at most 0.083, often below ω² on mixed-difficulty sets. Going to k = 5 helps a little; adding cases helps more.
- Because T = 0 is not deterministic on shared serving, k ≥ 2 is needed even for "deterministic" configurations, and the tester should keep the temperature the user would deploy with.

### Gaps
- Miller reports no empirical inter-model correlations or ω² values from real model pairs. Defaults for small task-specific sets have to be estimated from our own runs. Use pilot data: ω² is roughly `var(d_i) − mean(σ_A,i^2/k + σ_B,i^2/k)`.
- I did not read the full Madaan et al. paper, so no numeric seed-variance figures are given here.

## 2. pass@k (Chen et al. 2021) vs pass^k (tau-bench), and how to report them with intervals

### Takeaway
Both are per-task unbiased combinatorial estimators averaged over tasks. With n trials per task and c successes, pass@k = 1 − C(n−c,k)/C(n,k) and pass^k = C(c,k)/C(n,k). When k equals the number of trials, they reduce to "any pass" and "all pass" indicators per case. Report them as a mean over cases with an item-level interval.

### Cited Findings
- tau-bench (Yao, Shinn, Razavi, Narasimhan; arXiv 2406.12045, 17 Jun 2024) defines pass^k as "the chance that all k i.i.d. task trials are successful, averaged across tasks". Unbiased estimators: `pass^k = E_task[ C(c,k)/C(n,k) ]` and `pass@k = 1 − E_task[ C(n−c,k)/C(n,k) ]`. pass^k falls as k grows while pass@k rises. Main results used at least 3 trials per task. gpt-4o scored pass^8 < 25% in the retail domain. — [arXiv 2406.12045](https://arxiv.org/html/2406.12045)
- Chen et al., "Evaluating Large Language Models Trained on Code", arXiv 2107.03374, 7 Jul 2021. It introduced the pass@k evaluation, and its abstract reports 70.2% of problems solved with 100 samples per problem. — [arXiv 2107.03374](https://arxiv.org/abs/2107.03374)
- Inspect AI ships epoch reducers `pass_at_{k}`, `pass_k_{k}` and `at_least_{k}`. Metrics such as `stderr` "normally operate on a reduced score view, where epoch scores for each sample are combined into a single score". — [Inspect metrics docs](https://inspect.aisi.org.uk/metrics.html)

### Inferences
- Our k = n = 3 case: pass@3 per case = 1[c ≥ 1] and pass^3 per case = 1[c = 3]. These are binary per-case indicators over independent cases, so a **Wilson interval on (#cases with indicator = 1, n_cases) is valid** for both. That use of Wilson is correct, unlike the attempt-level one.
- If pass@k or pass^k is reported for k < n_trials (for example pass^2 from 3 trials), per-case values are fractions like 1/3. Wilson no longer applies, so use the item-level t-interval or a bootstrap over cases.
- I could not quote the biased plug-in estimator `1 − (1−p̂)^k` from the paper because the PDF did not extract. My understanding is that Chen et al. call it biased and recommend the combinatorial form, but that is not verified here.

### Gaps
- Chen et al.'s numerically stable numpy implementation, and their n = 200 / k ≤ 100 setting, could not be verified (the PDF did not extract).

## 3. Paired tests for two models on the same items with k repeats (the key decision)

### Takeaway
**Do not switch to the binary "all k pass" outcome as the main comparison.** It is a valid test, but it answers a different question (a pass^k reliability difference) and discards information. It had the lowest power of the options simulated. The current "count went up vs down" exact test is already a valid exact **sign test** on the per-case difference in pass counts. It is mislabeled as McNemar (it is McNemar only when k = 1). The best main test is a **paired test on per-case pass-proportion differences** `d_i = (c_B,i − c_A,i)/k`. Use a sign-flip permutation test, or keep the sign test, and pair it with Miller's paired SE and CI for the mean difference.

### Cited Findings
- Fagerland, Lydersen, Laake (BMC Med Res Methodol 2013;13:91), "The McNemar test for binary matched-pairs data: mid-p and asymptotic are better than exact conditional". The mid-p version stayed at or below the nominal level in all 9,595 scenarios studied and had almost the power of the asymptotic test. The exact conditional test is conservative. Mid-p = exact p minus half the point probability. Switching from the asymptotic test to mid-p or exact unconditional adds 0–3 to the required sample size. — [Fagerland et al. 2013](https://link.springer.com/article/10.1186/1471-2288-13-91)
- Fagerland, Lydersen, Laake (Stat Med 2014;33:2850-2875), "Recommended tests and confidence intervals for paired binomial proportions". It compared 24 methods and found the best tests are the asymptotic McNemar test and the McNemar mid-p test. For the difference it recommends "two simple confidence intervals with closed-form expressions and the asymptotic score interval". — [Wiley abstract via search](https://onlinelibrary.wiley.com/doi/10.1002/sim.6148) (page returned 403; wording comes from search-result snippets)
- Miller: paired inference on question-level differences, with the clustered version when questions are grouped. Per-question scores can be means of K samples. — [arXiv 2411.00640](https://arxiv.org/html/2411.00640)
- Practice in recent papers: one used paired Wilcoxon signed-rank tests on per-problem solve indicators with Bonferroni correction and 1,000-sample bootstrap CIs. — [EsoLang-Bench arXiv 2603.09678](https://arxiv.org/pdf/2603.09678)
- **[own simulation]** Rejection rate at α = 0.05, n cases, k = 3, B's logit shifted by Δ relative to A:

| n, Δ | all-k binary + exact McNemar (planned fix) | count-direction exact sign test (current) | paired z on d_i | sign-flip permutation on d_i |
|---|---|---|---|---|
| 30, 0 (type I) | 0.014 | 0.028 | **0.074** (anti-conservative) | 0.029 |
| 30, 0.5 | 0.066 | 0.173 | 0.290 | 0.190 |
| 30, 1.0 | 0.264 | 0.509 | 0.685 | 0.573 |
| 60, 0 (type I) | 0.029 | 0.031 | 0.052 | 0.037 |
| 60, 0.5 | 0.193 | 0.360 | 0.485 | 0.426 |
| 60, 1.0 | 0.640 | 0.880 | 0.952 | 0.924 |

### Inferences
- **Validity of the current test.** Under H0 (each case has the same per-attempt pass probability for A and B, and runs are independent), `c_A,i` and `c_B,i` are exchangeable. P(up) = P(down) for every case, so the exact binomial on (#up, #down) is an exact sign test. It is valid and keeps its level (0.028–0.031 in the simulation). It ignores magnitude: 0→3 counts the same as 2→3.
- **The planned fix loses power.** In the simulation it needed roughly twice the effect size to reach the power of the current sign test, because cases moving 0→2 or 1→2 become invisible. Only use it when the product question really is "is the candidate more *reliably* correct (all k pass)?". Then it is McNemar on pass^k indicators and should be labeled that way, as a secondary reliability comparison.
- **Recommended main comparison (formulas).** For each case i with k attempts per run:
  - `d_i = c_B,i/k − c_A,i/k ∈ {−1, −2/3, …, 1}`, and `d̄ = (1/n) Σ d_i`, which is the paired difference in mean pass rate.
  - `SE = sd(d_i)/sqrt(n)` with `sd` using n−1 (Miller Eq. 7). The 95% CI is `d̄ ± t_{0.975, n−1} · SE`. Use the t-critical value, not 1.96: the z version over-rejected at n = 30.
  - p-value: a sign-flip permutation test. The statistic is `|mean(s_i · d_i)|` with `s_i ∈ {±1}`. Enumerate exactly when there are at most ~20 nonzero `d_i`, otherwise use Monte Carlo with B = 10,000 and `p = (1 + #{T* ≥ T_obs}) / (B + 1)`. It is exact under the paired-exchangeability null, held its level (0.029/0.037), and had more power than the sign test.
  - If a single dependency-free closed form is preferred, keep the existing exact test, but rename it to "exact sign test on per-case pass counts" and report `d̄` with its CI next to it.
  - Optional: a mid-p variant of the sign/McNemar test is less conservative and kept nominal level in all 9,595 scenarios in Fagerland 2013.
- **Clustering.** If cases come in families (templates, categories generated from one seed, such as the "capital of X" variants in the 300-case set), use Miller's paired clustered SE (Eq. 8) on `d_i`, or permute and bootstrap by cluster. The per-case mean already handles clustering of the k repeats.
- Wilcoxon signed-rank on `d_i` is an option. With k = 3 there are many tied and zero differences, so the permutation test on the mean is simpler and targets the reported quantity (`d̄`) directly.

### Gaps
- I found no published LLM-eval paper that compares binary all-k McNemar with per-item-proportion paired tests head to head. The power comparison above is only my simulation.
- Agresti–Min and Bonett–Price formulas were not verified from primary text (see section 6).

## 4. Multiple-model comparisons: Holm, Bonferroni, BH; ranking with confidence

### Takeaway
For a small candidate set (2–6 models vs one baseline, or all pairs), Holm controls the family-wise error rate (FWER) and is uniformly more powerful than Bonferroni, so it is a sound default. BH controls the false discovery rate (FDR) instead, which suits screening many prompts or configs. For "which model is best", follow Chatbot Arena: rank = 1 + number of models whose lower confidence bound is above this model's upper bound, using simultaneous CIs.

### Cited Findings
- Chatbot Arena (Chiang, Zheng, Sheng, Angelopoulos et al.; arXiv 2403.04132, Mar 2024) fits Bradley–Terry coefficients by reweighted MLE. It considered pivot bootstrap and sandwich robust SEs and deployed sandwich because it is narrower in large samples. Rank = 1 + number of models whose lower bound exceeds this model's upper bound. A simultaneous confidence set (chi-squared, CLT-based) provides the multiplicity correction. Active sampling picks pairs by expected CI shrinkage. — [arXiv 2403.04132](https://arxiv.org/html/2403.04132)
- Kotawala 2026: the unresolved-pair pattern survives multiplicity correction and anytime-valid sequential testing. — [arXiv 2605.30315](https://arxiv.org/abs/2605.30315)

### Inferences
- **Holm procedure.** Sort the m p-values `p_(1) ≤ … ≤ p_(m)`. Reject `H_(j)` while `p_(j) ≤ α/(m − j + 1)` and stop at the first failure. Adjusted values: `p̃_(j) = max_{l ≤ j} min(1, (m − l + 1) p_(l))`. For a baseline vs m candidates, m = number of candidates. For all pairs, m = M(M−1)/2.
- **BH procedure.** Find the largest j with `p_(j) ≤ (j/m) α` and reject `H_(1..j)`.
- Bradley–Terry is meant for pairwise preference data. For a shared item set with per-item outcomes, simpler options are pairwise paired tests with Holm, or a paired bootstrap over cases of the rank vector, which gives rank intervals. Bradley–Terry adds little with 2–6 models.

### Gaps
- Holm (1979, Scand J Stat) and Benjamini–Hochberg (1995, JRSS-B) are standard, but I did not fetch them this session. The formulas above are standard textbook statements and come with no fetched source.

## 5. Sample size and power for paired designs; minimum discordant pairs; sequential caveats

### Takeaway
With a paired design and moderate disagreement between models, detecting a 20-point difference takes about 50–80 cases, a 10-point difference about 120–230, and a 5-point difference about 300–940. These need 80% power at two-sided α 0.05, and the number depends heavily on how often the models disagree. The exact sign/McNemar test cannot reach p < 0.05 with fewer than 6 discordant cases, and only does so when all 6 go one way.

### Cited Findings
- Miller Eq. 9 and examples (969 questions for δ = 3 pts with ω² = 1/9; minimum detectable effect 13.2% → 7.5% when K goes 1 → 10 at n = 198). — [arXiv 2411.00640](https://arxiv.org/html/2411.00640)
- The paired power shortcut "Cohen's h times (1 − ρ)" is wrong by about 2x for close comparisons. — [arXiv 2605.30315](https://arxiv.org/abs/2605.30315)
- **[own computation]** Exact two-sided binomial (sign/McNemar), α = 0.05. This is the largest minority count still significant for N discordant cases: N ≤ 5 none; N = 6–8: 0; 9–11: 1; 12–14: 2; 15–16: 3; 17–19: 4; 20–22: 5; 25: 7; 30: 9. Mid-p is slightly less strict: N = 5 with 5–0 is significant, as are 8 with 7–1 and 11 with 9–2.
- **[own computation]** Paired binary design (Connor-type formula `n = [z_{α/2} sqrt(ψ) + z_β sqrt(ψ − δ^2)]^2 / δ^2`, where ψ = discordance rate), at 80% power and two-sided α 0.05:
  - δ = 0.05: ψ = 0.10 needs 312 cases, ψ = 0.25 needs 783, ψ = 0.30 needs 940.
  - δ = 0.10: ψ = 0.15 needs 116, ψ = 0.20 needs 155, ψ = 0.30 needs 234.
  - δ = 0.20: ψ = 0.25 needs 47, ψ = 0.30 needs 57, ψ = 0.40 needs 77.
- **[own computation]** Miller Eq. 9 with `σ^2 = 0.15` (average p(1−p)) and ω² ∈ {0.05, 0.10}. K is the repeat count k:

| δ | K = 1 | K = 3 | K = 5 |
|---|---|---|---|
| 0.05 | 1099–1256 | 471–628 | 346–503 |
| 0.10 | 275–314 | 118–157 | 87–126 |
| 0.20 | 69–79 | 30–40 | 22–32 |

### Inferences
- Practical default: on a 20–50 case set, only differences of about ≥ 20 points are detectable. The UI should show the minimum detectable effect, or say "underpowered", rather than imply that "within noise" means "no difference".
- Compute the minimum detectable effect for the user: `MDE = (z_{α/2} + z_β) · sd(d_i)/sqrt(n)`, with `sd(d_i)` taken from the comparison itself or a pilot.
- **Sequential testing caveat.** Re-running a fixed-α test after every batch and stopping at the first p < 0.05 inflates type I error. If the tester supports "add more cases until significant", it needs alpha spending (Pocock or O'Brien–Fleming) or anytime-valid e-values/confidence sequences. Kotawala 2026 uses the latter.

### Gaps
- The Connor 1987 primary source for the paired sample-size formula, and the sequential-testing references (O'Brien–Fleming, anytime-valid methods), were not fetched. The formulas are standard but marked unverified here.

## 6. Confidence intervals for proportions and paired differences

### Takeaway
For a single proportion over independent units, use Wilson; the repo's implementation matches the standard formula. Clopper–Pearson is "wastefully conservative". For a paired difference, Fagerland 2014 recommends two closed-form intervals (very likely Bonett–Price adjusted Wald and Newcombe's MOVER-Wilson) and the Tango asymptotic score interval. With k repeats, the per-case-mean t-interval or bootstrap replaces all of these.

### Cited Findings
- Brown, Cai, DasGupta, "Interval Estimation for a Binomial Proportion", Statistical Science 16(2):101–133, 2001. They recommend Wilson or equal-tailed Jeffreys for small n and Agresti–Coull for larger n (a later paper puts the cut at n ≈ 40). "The Clopper–Pearson interval is wastefully conservative and is not a good choice for practical use" unless strict coverage at or above nominal is required. The Wald interval is "far more erratic and inadequate than is appreciated". — [Project Euclid](https://projecteuclid.org/journals/statistical-science/volume-16/issue-2/Interval-Estimation-for-a-Binomial-Proportion/10.1214/ss/1009213286.full)
- Wilson: `(p̂ + z²/2n ± z·sqrt(p̂(1−p̂)/n + z²/4n²)) / (1 + z²/n)`. This matches `reliability.py` lines 26–33. — formula per [Brown et al. 2001](https://projecteuclid.org/journals/statistical-science/volume-16/issue-2/Interval-Estimation-for-a-Binomial-Proportion/10.1214/ss/1009213286.full)
- Paired difference: Tango (1998) recommended his score interval for large |d|. Newcombe (1998) gave Wilson- or Jeffreys-based intervals for small |d| (Fagerland 2014 Eqs. 24–25). Bonett & Price (2012) found their adjusted Wald (Fagerland 2014 Eq. 16) performs as well as or better than Newcombe. — [arXiv 2108.11578](https://arxiv.org/pdf/2108.11578); the R package `ratesci` implements Tango, MOVER with Newcombe's correlation correction, and Bonett–Price. — [ratesci](https://petelaud.github.io/ratesci/)

### Inferences
- The following formulas are from my own knowledge and were not verified against the primary text this session. Let n be the number of pairs, b the count A-fail/B-pass and c the count A-pass/B-fail.
  - **Bonett–Price:** `p̃_b = (b+1)/(n+2)`, `p̃_c = (c+1)/(n+2)`, CI = `(p̃_b − p̃_c) ± z·sqrt((p̃_b + p̃_c − (p̃_b − p̃_c)^2)/(n+2))`.
  - **Agresti–Min (2005):** add 0.5 to each of the four cells before the Wald interval.
  - **Newcombe:** combines the two Wilson intervals with a φ correlation correction.
- For our k = 3 data these binary-pair intervals only apply to binary per-case outcomes, such as pass^3 or pass@3 indicators. For the main metric (mean pass rate over attempts), use `d̄ ± t·SE_paired` from section 3, or a paired bootstrap percentile/BCa interval over cases with B ≥ 2,000.

### Gaps
- Exact equation text from Fagerland 2014 was unavailable (403). Treat the identification of the "two closed-form intervals" as probable, not confirmed.

## 7. What other tools do (Inspect AI, lm-eval-harness, promptfoo, HELM)

### Takeaway
Inspect AI and lm-eval-harness report standard errors. Inspect adds clustered SE and bootstrap and reduces epochs per sample before computing them, which is the Miller-consistent design. I found no official promptfoo or HELM documentation on CIs for repeats.

### Cited Findings
- Inspect AI: `stderr()` is the "Standard error of the mean" and accepts `cluster=` (for example `stderr(cluster="category")`). `bootstrap_stderr` is the "Standard deviation of a bootstrapped estimate of the mean. 1000 samples are taken by default" and takes `num_samples` and `seed`. Metrics run on per-sample scores reduced across epochs. The default reducer is `mean`; the others are `median`, `mode`, `max`, `min`, `majority`, `pass_at_{k}`, `pass_k_{k}`, `at_least_{k}` and `collect`. — [Inspect metrics](https://inspect.aisi.org.uk/metrics.html); most scorers report `accuracy` and `stderr` — [Inspect scorers](https://inspect.aisi.org.uk/scorers.html)
- lm-evaluation-harness: `mean_stderr(arr) = sample_stddev(arr)/sqrt(len(arr))` with Bessel's correction. Bootstrap SE is used for `median`, `matthews_corrcoef`, `f1_score`, `perplexity`, `bleu`, `chrf`, `chrfpp`, `ter` and `nanmean` when `bootstrap_iters > 1`. Groups use `pooled_sample_stderr` (size-weighted) or `unweighted_mean_stderr = sqrt(Σ se^2)/m`. The source warns against `combined_sample_stderr` "unless a statistician has told you it's the right thing to do". — [lm-eval metrics.py](https://github.com/EleutherAI/lm-evaluation-harness/blob/main/lm_eval/api/metrics.py)
- An open issue on another small eval harness describes the same problem: "a 3-point swing between two runs of a 20-case suite is usually noise". It proposes Wilson for pass rates, bootstrap over cases and repeats for mean scores, and a paired test (paired bootstrap or sign test) for comparisons. — [allenheltondev/llm-eval-harness #25](https://github.com/allenheltondev/llm-eval-harness/issues/25)

### Inferences
- Our tester's statistics would match Inspect's pattern if it (a) reduced the k attempts per case to a mean, (b) computed SE/CI over cases, optionally clustered by category or template, and (c) ran paired tests on per-case differences.

### Gaps
- promptfoo (`--repeat`) and HELM statistical reporting: no primary documentation found in this session. Whether they report CIs remains unverified.
- No paired test was found in Inspect or lm-eval-harness documentation. Both report per-model SE only.

## 8. LLM-as-judge reliability

### Takeaway
Judges reach human-level agreement on open-ended preference tasks but show systematic position, verbosity and self-enhancement biases. Validate each judge against a human-labelled sample for the specific task, and treat judge noise as another variance source, for example by repeating judge calls and swapping positions.

### Cited Findings
- Zheng et al., "Judging LLM-as-a-Judge with MT-Bench and Chatbot Arena" (NeurIPS 2023 D&B; arXiv 2306.05685). The GPT-4 judge matched human preferences at >80% agreement, about equal to human–human agreement (58 experts on 80 MT-Bench questions, plus crowd votes). All judges showed strong position bias, mostly favoring the first position. The paper also documents verbosity and self-enhancement bias. Mitigations are swapping positions (counting inconsistent verdicts as ties) and few-shot examples, which helped GPT-4 but shifted GPT-3.5's bias to the second position. — [NeurIPS 2023 paper](https://proceedings.neurips.cc/paper_files/paper/2023/file/91f18a1287b398d378ef22505bf41832-Paper-Datasets_and_Benchmarks.pdf)
- Later work cites the need for "empirical calibration against human annotators on each target task". It notes that much judge work used single-trial evaluation, and that ensembles ("juries", Verga et al. 2024) reduce single-judge bias. — [The Coin Flip Judge? arXiv 2606.13685](https://arxiv.org/pdf/2606.13685)
- Human labels are not a perfect gold standard either (authority and misinformation-oversight biases). — [arXiv 2512.16041](https://arxiv.org/pdf/2512.16041)

### Inferences
- For a task-specific tester, model-graded cases need:
  - a held-out human-labelled set of ≥ 50–100 items per rubric, with judge–human agreement reported as Cohen's κ, plus a Wilson CI on raw agreement;
  - for pairwise judging, position swapping, counting inconsistent pairs as ties or failures;
  - k ≥ 2 judge samples per response to estimate judge noise.
- Deterministic oracles (exact_match, json_schema) in the current dataset avoid this whole class of error, so prefer them wherever possible.

### Gaps
- I did not fetch a peer-reviewed source with quantitative recommendations for validation-set size or a κ threshold. The 50–100 figure is a heuristic, not cited.

---

### Concrete recommendation summary for the tester (derived from the above)
1. **Single-run pass rate.** Replace Wilson-on-attempts with the per-case mean `m̄ = mean_i(c_i/k)`, `SE = sd(c_i/k)/sqrt(n)` and CI `m̄ ± t_{n−1}·SE` (or a bootstrap over cases; clustered by template or category when cases are families). Keep Wilson where it is valid: k = 1 runs, and pass@k or pass^k indicators when k equals the number of trials.
2. **Two-run comparison.** Report `d̄ = mean_i((c_B,i − c_A,i)/k)` with the paired CI `d̄ ± t_{n−1}·sd(d_i)/sqrt(n)` (Miller Eq. 7). Use a sign-flip permutation p-value, or keep the existing exact test renamed "exact sign test on per-case pass counts". Do **not** make all-k-pass McNemar the main test. Offer it only as a labeled "pass^k reliability" comparison.
3. **Multiple candidates.** Apply Holm to the per-candidate p-values. Rank with "1 + number of models significantly better".
4. **Power.** Display the minimum detectable effect `(z_{α/2} + z_β)·sd(d_i)/sqrt(n)`, and the fact that an exact sign/McNemar test needs ≥ 6 one-directional discordant cases. On 20–50 case sets, expect only ~20-point differences to be detectable.
5. **One runnable check.** A unit test asserting: (a) `mcnemar_exact(6,0)` gives p = 0.03125 and `mcnemar_exact(5,0)` gives p = 0.0625 (already present); (b) the per-case-mean CI is wider than Wilson-on-attempts when the cases' k attempts agree perfectly (for example 10 cases all 3/3 or 0/3).
