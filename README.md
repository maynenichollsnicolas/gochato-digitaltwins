# GoChato Digital Twins

**From a store’s unit economics to an expert-approved Meta Ads plan.**

Go Chato is a pilot that turns a specialist’s way of working into an AI assistant a small business can use. Its first workflow takes an online store from an intake conversation to a four-week Meta Ads plan that Caro, a performance-marketing expert, reviews and approves.

[**Product website**](https://gochato.com/) · [**Official case study**](https://gochato.com/case-study) · [**Completed runs**](docs/completed-runs.html) · [Technical walkthrough](portfolio/architecture.md)

## Two completed prototype runs

The public case study explains the product workflow. The completed runs show how it played out with two fictional stores. Each walkthrough covers the intake, objectives, return on ad spend, campaign structure, expert changes, exact approval version, and delivered plan.

| Run | What it shows |
| --- | --- |
| [Rama Taller](docs/completed-runs.html#rama) | Six decisions changed in expert review. The plan passed the final delivery check after a missing confirmation was recorded. |
| [Lino Casa](docs/completed-runs.html#lino) | Four editorial changes clarified the explanation while preserving the campaign decisions. The final check passed on its first attempt. |

## Try the quick workspace demo

| Try it as | What to look for |
| --- | --- |
| [Store owner](https://maynenichollsnicolas.github.io/gochato-digitaltwins/owner-en.html) | Open Luma’s plan beside the conversation. Inspect how its target return on ad spend follows from its costs, then work through the implementation checklist. |
| [Expert reviewer](https://maynenichollsnicolas.github.io/gochato-digitaltwins/expert-en.html) | Try an adjustment, compare plan versions, and approve the current version. |

Luma and Elena are fictional. The public demo uses scripted chat and browser-only state. Reloading resets it.

## What I designed and built

- **An owner workflow that turns a conversation into a usable plan.** The owner confirms the diagnosis, objectives, economics, and inputs to the campaign structure. The output gives them a plan they can implement in Ads Manager.
- **An expert review workflow with a decision trail.** The expert can inspect the rationale, ask the owner for clarification, and approve a particular version. The owner receives the approved plan.
- **Deterministic economics and explicit quality checks.** A Python calculator handles the return-on-ad-spend math. Stage-specific checks and a separate model-based evaluator check the work before expert review.

In the timed v2 evaluation, the accepted Rama Taller plan took **60 minutes of expert review** and its estimated model cost was **US$9.84**. Lino Casa is a separate completed run with no measured expert review time. [Portfolio notes](portfolio/case-study.md) explain the evaluation scope and what I learned.

## Explore the build

| Area | Contents |
| --- | --- |
| [Public demo](docs/) | Bilingual static HTML, JavaScript interactions, and the GoChato design system |
| [Prototype source](backoffice/) | Python, FastAPI, and Jinja back office for owner and expert views, workflow orchestration, and plan review |
| [ROAS calculator](skills/required-roas/required_roas.py) | Deterministic economics and sensitivity analysis |
| [Worked example](examples/luma-campaign-plan.md) | An English brief, approval decision, and campaign plan for a fictional store |
| [Tests](backoffice/tests/) | Synthetic fixtures and checks for routes, role boundaries, document visibility, and the browser workspace |

## Run locally

Start the public demo from the repository root.

```sh
python3 -m http.server 8001 --bind 127.0.0.1 --directory docs
```

Open [localhost:8001](http://127.0.0.1:8001/). The [prototype guide](backoffice/README.md) covers running the FastAPI views and tests with Python 3.10 or later.
