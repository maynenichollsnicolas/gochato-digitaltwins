# GoChato Digital Twins

## Portfolio notes

The [official Go Chato case study](https://gochato.com/case-study) is the primary product narrative. It covers the five-stage workflow, the eight-part owner deliverable, the expert and agent roles, and the operating controls. These notes explain my contribution and link to the concrete evidence behind the workflow.

A small online store can get a list of campaign ideas from a chatbot in seconds. Deciding which campaigns make sense for that store takes more work. Someone has to know what the business can afford to pay for a sale, what the owner can realistically execute, and when the inputs are too weak to support a recommendation.

I used that problem to test the broader GoChato idea: could an AI assistant take on the repeatable parts of a specialist’s job and give the specialist enough control to stand behind its work?

### My role

I narrowed the concept to one deliverable, an implementable Meta Ads plan for a small online store. I designed the owner and expert journeys, built the local back-office prototype with Codex, and ran simulated stores through it. I worked with a performance-marketing expert to translate her way of working into workflow rules and used her revisions to see where the assistant’s judgment fell short.

### Product decisions and tradeoffs

**Start with the economics.** The owner confirms order value, non-ad costs, and the contribution margin they want after ads. A Python utility calculates what the store can afford to spend to acquire an order and the return on ad spend that implies. The assistant can explain the result and missing inputs while the underlying numbers remain reproducible.

**Let each person confirm what they know.** The store owner confirms the inputs about their business. The expert reviews campaign choices, assumptions, and tradeoffs. The prototype brings the expert in before delivery, with a specific version to approve and a record of revisions. In the browser demo, you can try a change before approving to see that distinction.

**Measure the work required to get to approval.** I added checks at each stage, recorded the model runs, and treated expert corrections as evidence. A clean draft can still be wrong in ways that matter to campaign strategy. Tracking where the expert intervenes gives the next iteration a concrete target.

### What the prototype showed

| Observation | What I took from it |
| --- | --- |
| One plan reached acceptance across five simulated stores in the timed v2 evaluation. The stores entered at different points and several were partial runs. Lino Casa was a separate completed run excluded from that evaluation because expert time was unavailable. | The workflow reached explicit sign-off. The timed sample does not support a completion-rate estimate. |
| The accepted Rama Taller plan took 60 minutes of expert review. The final review round changed six decisions. | Expert judgment was still a material part of delivery. I would focus the next iteration on identifying which kinds of changes recur across plans. |
| Fourteen of 21 stage checks passed on the first try. | Stage checks made first-pass failures visible. Expert review was still necessary to judge the quality of campaign decisions. |
| The accepted run’s recorded model cost was estimated at US$9.84. | Model cost was measurable within the prototype. A business case would also need verified review costs, delivery capacity, and evidence that stores would pay. |

Source: December 1, 2026 v2 prototype metrics. The stores in these runs were simulated. The expert review happened in the local prototype. The evidence covers the workflow through sign-off and does not measure paid demand, campaign performance, or customer outcomes.

### Try the work

1. Read the [official Go Chato case study](https://gochato.com/case-study) for the full product workflow.
2. Explore the [Rama Taller and Lino Casa runs](../docs/completed-runs.html) for the completed work, the review decisions, and the original Spanish deliverables.
3. Open the [quick workspace demo](https://maynenichollsnicolas.github.io/gochato-digitaltwins/owner-en.html) to try the controls or read the [technical walkthrough](architecture.md) to see the implementation.
