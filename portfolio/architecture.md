# Technical walkthrough

The prototype turns a conversation into structured artifacts that someone can inspect, revise, and approve. The public site reproduces the owner and reviewer interaction with a fictional scenario. The Python back office is a separate local application.

| Stage | Source of truth | What moves forward |
| --- | --- | --- |
| Diagnose the store | Owner’s answers and confirmation | Business profile, sales process, and ad baseline |
| Set objectives | Owner’s priorities and available baseline | Objective, key results, and their assumptions |
| Calculate required return | Inputs for order value, costs, and target margin | Reproducible return-on-ad-spend threshold and scenarios |
| Design campaigns | Confirmed inputs and campaign judgment | Proposed campaigns, audiences, budget allocation, and implementation plan |
| Review and deliver | Expert revisions and explicit approval | Approved plan version and owner checklist |

## Implementation

- **Presentation.** [FastAPI routes](../backoffice/app.py), [Jinja templates](../backoffice/templates/), and the [workspace model](../backoffice/workspace.py) render the conversation beside the working documents. The [browser demo](../docs/) serves the fictional scenario without a backend.
- **Orchestration.** The [workflow service](../backoffice/orchestrator.py) carries state through stages, invokes checks, and preserves artifacts. The [workspace adapter](../backoffice/agent_workspace.py) assembles scoped files for each run.
- **Economics.** The [calculator](../skills/required-roas/required_roas.py) computes the amount available for advertising on each order. It uses cost ranges when inputs are uncertain and reports when the requested margin leaves no room for ad spend.
- **Review and delivery.** The [review store](../backoffice/review.py) tracks revisions and version-specific approval. The [read models](../backoffice/readmodels.py) assemble documents and delivery artifacts for the relevant role.
- **Evaluation.** Mechanical rules belong in code. A separate model-based judge reads the stage’s criteria and evidence. Expert revisions show which decisions still require judgment. The design calls for a person to accept any policy fix, then replay a frozen case before adopting it.

The hosted demo resets on reload. The source release includes the local back-office application, representative workflow code, and synthetic test fixtures. Replaying the original live agent workflow requires the original runtime and method inputs. See the [prototype guide](../backoffice/README.md) for the reproducible local entry points.
