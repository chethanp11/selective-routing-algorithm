# Selective Routing Algorithm

**Should your AI agents route between models at all?** Start with one approved model per task. Open up a choice only where you can show what it buys you.

Imagine you change the prompt that writes a query. Which models could receive that prompt? Which reports depend on the result? Those two questions tell you how much work a release can create.

## Try a card portfolio

[When Does Model Routing Become Economically Justified?](https://chethan-space.vercel.app/insights/when-is-a-second-model-worth-it) · [Evaluation walkthrough](https://www.youtube.com/watch?v=fV84oBQuaVo)

[Watch the cost comparison](https://www.youtube.com/watch?v=PkHlRWbKfAc) · [How Does Model Routing Adapt as Tasks Get Harder?](https://www.youtube.com/watch?v=HVwal_nJEIg) · [See the missed requirement at 00:56](https://www.youtube.com/watch?v=HVwal_nJEIg&t=56s) · [Lab guide](lab/README.md)

Open `lab/index.html` locally. Start with Conversation, switch to Extra review and compare the payback. Replay a summary, a variance explanation and a failed fallback. Then change the shared prompt and check the downstream scope. All examples are synthetic.

To rebuild and check the portfolio example with Python 3.10+ and Node 18+ from the repository root, run

```sh
python3 -m lab.portfolio
node lab/economics.cjs
python3 -m lab.build
python3 -m unittest lab.test_lab
node --test lab/test.cjs
```

## What routing adds to evaluation

![Four tasks and four models. Fixed routing supports four pairs, selective routing five and unrestricted routing sixteen.](docs/diagrams/comparison.svg)

Suppose each of four steps runs once. Each approved task–model pair has 100 test cases. Only the coding prompt changes in the last column.

| Policy | Task–model pairs | Possible end-to-end assignments | Initial component runs | Coding retest runs |
| --- | ---: | ---: | ---: | ---: |
| Fixed model per task | 4 | 1 | 400 | 100 |
| Route coding only | 5 | 2 | 500 | 200 |
| Four choices at every step | 16 | Up to 256 | 1,600 | 400 |

The pairs add up. The choices along a path multiply. Four independent choices at each of four steps give 4 × 4 × 4 × 4 possible assignments. **256 is an upper bound, not a test quota.** One assignment can still need many test cases.

The counts above exclude two kinds of work.

- **Routing decisions.** Check that routine and difficult requests reach eligible models. Test boundary cases, fallback selection and handoff to review.
- **Whole workflows.** Replay reachable paths where a bad handoff would matter. For example, a tool can return 12,500 cents correctly and a downstream agent can still report $12,500 instead of $125.

## When would I route?

Keep extraction, summarization and reasoning fixed. Try a second model for coding on the same held-out reports. Check correctness, latency and failure rates first. Then compare total cost per accepted report, including retries, routing, regression tests and human review.

Keep the extra route if it meets a requirement the fixed setup misses at an acceptable cost, or if it preserves quality and saves more than it costs to maintain. Otherwise, stay fixed. [Work through the numbers](docs/EVALUATION.md).

## How it works

1. **Compare options offline.** The planner compares single models and pairs using your traffic, prices and quality scores. It prefers one model unless a pair covers otherwise unmet needs or saves money after extra testing and maintenance.
2. **Approve the choices.** Test the recommendation on separate examples. You decide which models each task may use.
3. **Route each request.** Your application or classifier supplies the difficulty. The router chooses the least expensive qualifying primary.
4. **If no primary qualifies, check the fallback.** The router applies the same requirements to one pre-approved reserve. If that also fails or no fallback is configured, the application can hold just this request for review.

![For routine coding, C and D both qualify and C costs less. For complex coding, only D qualifies. If neither qualifies, check an approved fallback or request review.](docs/diagrams/coding.svg)

For example, suppose C misses the quality minimum and D exceeds the budget. A slower model E can handle the request if it meets both limits and the latency target. Configure it in `task_fallbacks`. E never competes on price with an eligible primary. [Run the fallback example](docs/INTEGRATION.md#handle-a-request-when-no-primary-qualifies).

The table above excludes E. Adding it to the selective setup brings the total to six pairs and 600 initial component runs. Tell the [release planner](SELECTIVE_ROUTING.md#3-plan-release-tests) which prompts or models changed. It lists the combinations to retest and the tasks that need a workflow review.

## Try it offline

From the repository root, run this with Python 3.10 or newer. No packages, API keys or network access required.

```bash
python3 -m demo.build
```

Open the file link it prints. Lower monthly coding requests from **100,000 to 10,000**. The recommendation switches to a fixed model because the savings no longer cover the extra cost. Reset, then choose **Model C upgraded** to see which tests need rerunning.

[Inspect the simulator template](demo/template.html) · [See the example calculations](docs/EVALUATION.md)

The simulator uses synthetic data. Your results will depend on your workload and evaluation costs.

## Explore the toolkit

| I want to… | Guide |
| --- | --- |
| Understand the planner, router and model adapters | [Architecture](docs/ARCHITECTURE.md) |
| Choose models and plan regression tests | [Routing strategy and release planning](SELECTIVE_ROUTING.md) |
| Connect my application and run examples | [Integration guide](docs/INTEGRATION.md) |
| Look up configuration, outputs and errors | [API reference](docs/API.md) |
| Compare quality and cost on real workflows | [Evaluation guide](docs/EVALUATION.md) |
