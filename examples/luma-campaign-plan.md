# Luma worked example

This is a simplified portfolio example for a fictional home-goods store. Its figures are illustrative and independent of the scripted browser scenario.

**Owner goal.** Test whether Meta can bring in more orders while keeping at least 20% of each order after the costs and advertising shown below.

| Input | Assumption |
| --- | --- |
| Average order value | CLP 30,000 |
| Product, packaging, fulfillment, and payment fees | CLP 15,000 per order |
| Contribution left after ads | CLP 6,000 per order |
| Maximum ad cost per order | CLP 9,000 |
| Required return on ad spend | 3.33× |

The calculation leaves CLP 9,000 for ads after subtracting costs and target contribution from order value. Divide CLP 30,000 in revenue by CLP 9,000 in allowable ad spend to get the threshold. It is a planning constraint, not a forecast.

**Draft plan.** Confirm purchase tracking first. Start with one prospecting campaign and two creative hypotheses. Hold the second audience in reserve until the owner has enough purchase data to judge the first test. Compare actual cost per order against the CLP 9,000 threshold before deciding whether to increase spend.

**Example expert intervention.** The first draft split the starting budget across prospecting and retargeting. The reviewer saw that the store had no reliable audience-size data and asked the owner to verify traffic and purchase events. The revised version kept the starting budget together and made the second audience conditional.

**Delivery.** The owner can see why the split changed, which version was approved, and the setup steps to complete before spending. This example stops with plan delivery.

Run the original prototype calculator from the repository root:

```sh
python3 skills/required-roas/required_roas.py --input examples/luma-roas.json
```
