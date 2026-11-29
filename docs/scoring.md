# How EffortLens scores a ticket

EffortLens estimates a **Customer Effort Score (CES)** for every ticket, from
1.0 (effortless) to 7.0 (very high effort). The score is the sum of points from
two layers.

## The two layers

**Layer A: signals** (`effortlens.core.signals`). Facts counted from the ticket
history, with no model involved:

| Signal | How it is counted |
| --- | --- |
| `customer_message_count` | Public comments written by the customer. |
| `transfer_count` | Times the ticket moved to another group or team. |
| `reopened` | The ticket was solved or closed and opened again. |
| `channel_switch` | The customer wrote through more than one channel (email, chat, phone...). |
| `max_wait_hours` | Longest time the customer waited for a public agent reply. The wait starts at the first customer message after the last agent reply and ends at the next public agent reply. Internal notes do not end a wait. An unanswered wait runs until now, or until the last comment if the ticket is solved or closed. |
| `repeat_topic_30d` | The same requester opened a ticket with a similar subject in the 30 days before this one. Subjects are similar when their word sets overlap by at least 50% (Jaccard). Before comparing, subjects are lowercased, "Re:", "Fwd:" and "Fw:" prefixes and punctuation are removed, accents are dropped (so "ödeme" matches "odeme", and Turkish "İ"/"ı" match "i"), and words shorter than 3 letters are ignored. |

**Layer B: labels** (from the language model, see `effortlens.core.ports.LLMClient`).
The model reads the PII-masked ticket and returns a category, the business
impact (`none`, `degraded`, `blocked`), frustration (0 to 3), whether the
customer had to repeat information, and its confidence (0 to 1).

## The formula

```
CES = min(7, 1 + structural + impact + frustration + repeating)
```

Every weight lives in `weights` in `config.yaml`. The defaults:

| Rule | Points | Breakdown key |
| --- | --- | --- |
| Base | 1.0 | `base` |
| Customer wrote `customer_messages_min` (3) or more messages | `customer_messages` = 1.5 | `customer_messages` |
| Each transfer | `transfer_each` = 0.75, at most `transfer_max` = 2.0 | `transfers` |
| Similar ticket in the last 30 days | `repeat_topic_30d` = 1.0 | `repeat_topic` |
| Reopened | `reopen` = 1.0 | `reopen` |
| Channel switch | `channel_switch` = 0.5 | `channel_switch` |
| Longest wait is more than `wait_hours_min` (24) hours | `wait` = 0.5 | `wait` |
| Business impact | `impact`: none 0, degraded 1, blocked 2 | `impact` |
| Frustration | `frustration_each` = 0.5 per level (0 to 3) | `frustration` |
| Customer repeated information | `repeating_info` = 0.5 | `repeating_info` |

Note the edges: exactly 3 messages counts, exactly 24 hours of waiting does not.

Every score carries a `breakdown` with all ten keys, in the order above, zeros
included. The values add up to the score before the cap at 7, so you can always
see why a ticket got its number. The final CES is rounded to two decimals.

## Uncertainty

If the model's confidence is below `escalation.min_confidence` (0.6), the result
is marked `uncertain`. It is still scored and stored, but it never alerts anyone
on its own. Exactly 0.6 is not uncertain.

## Escalation

`effortlens.core.rules.decide_escalation` decides whether to alert, in this order:

1. **Uncertain** tickets never notify (reason `uncertain`), not even through
   `always_notify`.
2. **Channels.** Every `always_notify` entry whose business impact matches adds
   its channel. If CES is at or above `threshold` (5.0), the channel for the
   ticket's category from `routes` is added, or `default_channel` if the
   category has no route. Duplicates are removed; `always_notify` channels come
   first. No channels means no alert (reason `below_threshold`).
3. **Cooldown.** If an alert for this ticket went out less than `cooldown_hours`
   (12) ago, alert again only if the score rose by at least `rescore_delta`
   (1.0) since then (reason `rescore`). Otherwise stay quiet (reason `cooldown`).
   At exactly 12 hours the cooldown is over.
4. Otherwise alert: reason `threshold` if CES reached the threshold, else
   `always_notify`.

## Worked example

A hardware ticket: the customer has written three times, the ticket was
transferred twice, and the model says the customer is blocked (cannot take
payments) with frustration 1 and confidence 0.9.

| Rule | Points |
| --- | --- |
| base | 1.0 |
| customer_messages (3 ≥ 3) | 1.5 |
| transfers (2 × 0.75) | 1.5 |
| impact (blocked) | 2.0 |
| frustration (1 × 0.5) | 0.5 |
| everything else | 0.0 |
| **CES** | **6.5** |

6.5 is above the threshold of 5.0 and the ticket is not uncertain. With the
routes in `config.example.yaml`, the alert goes to `#support-urgent` (because
the impact is `blocked`) and `#support-hardware` (the category route), with
reason `threshold`.

By contrast, a first message from a customer with no business impact scores
1.0 and does not alert.
