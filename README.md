# Selective Routing Algorithm

**Use one AI model per task. Add a second where the benefit justifies the extra testing.**

## The problem 

Imagine a reporting assistant with four tasks and four available models. You change one coding prompt. How many models do you need to retest?

With a fixed assignment, you test one model. But if you pick a powerful model for the hardest coding requests, you pay its price for routine work too. With unrestricted routing, all four models can write code, so the same prompt change can mean testing all four.

## Where selective routing helps

Keep extraction, summarization and reasoning on one model each. Give coding two choices. Now a coding prompt change means retesting **two models**, and routine requests can use the cheaper one.

![Four models across four tasks. Fixed routing supports four combinations, selective routing five and fully dynamic routing sixteen.](docs/diagrams/comparison.svg)

For **initial sign-off**, assume 100 tests per approved combination. Selective routing takes **500 runs**. That’s 100 more than fixed routing and 1,100 fewer than unrestricted routing. Routing decisions and the final report still need separate checks.

## How it works

1. **Compare options offline.** The planner compares single models and pairs using your traffic, prices and quality scores. It prefers one model unless a pair covers otherwise unmet needs or saves money after extra testing and maintenance.
2. **Approve the choices.** Test the recommendation on separate examples. You decide which models each task may use.
3. **Route each request.** Your application or classifier supplies the difficulty. The router chooses the least expensive approved model that meets the request’s requirements.

![For routine coding, C and D both qualify and C costs less. For complex coding, only D qualifies. If neither qualifies, the router stops.](docs/diagrams/coding.svg)

Tell the [release planner](SELECTIVE_ROUTING.md#3-plan-release-tests) which prompts or models changed. It lists the combinations to retest and the tasks that need a workflow review.

## Try it offline

From the repository root, run this with Python 3.10 or newer. No packages, API keys or network access required.

```bash
python3 -m demo.build
```

Open the file link it prints. Lower monthly coding requests from **100,000 to 10,000**. The recommendation switches to a fixed model because the savings no longer cover the extra cost. Reset, then choose **Model C upgraded** to see which tests need rerunning.

[Preview the simulator](demo/preview.png) · [See the example calculations](docs/EVALUATION.md)

The simulator uses synthetic data. Your results will depend on your workload and evaluation costs.

## Explore the toolkit

| I want to… | Guide |
| --- | --- |
| Understand the planner, router and model adapters | [Architecture](docs/ARCHITECTURE.md) |
| Choose models and plan regression tests | [Routing strategy and release planning](SELECTIVE_ROUTING.md) |
| Connect my application and run examples | [Integration guide](docs/INTEGRATION.md) |
| Look up configuration, outputs and errors | [API reference](docs/API.md) |
| Compare quality and cost on real workflows | [Evaluation guide](docs/EVALUATION.md) |
