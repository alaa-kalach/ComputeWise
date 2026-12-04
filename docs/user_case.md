# User case: Dr. Ammar's lab, today and with ComputeWise (criterion 1)

## Whose case

Dr. Ammar teaches the Agentic Systems course at AUB and funds his students' AI and GPU use
himself. ComputeWise started from his description of how he does it today. In his words:

> As a professor, I usually send some students $100 every month for them to subscribe on
> OpenRouter or I pay myself for example $500 on OpenRouter for some students. And for
> RunPod, I pay a subscription of $2,000 in total for the students to use. However, I don't
> really manage how they are using those two platforms and their consumption.

What he wants, also his: four FYP teams with **$50 a month each**, usable on **either**
platform. A team that uses its $50 is stopped for the month. A team that spends nothing in
month 1 has **$100** in month 2.

How the numbers below were found:

| Mark | Meaning |
|---|---|
| **His** | Dr. Ammar's own description (the project brief) |
| **Measured** | Read from the real RunPod and OpenRouter APIs on Nov 11, 2026 (`docs/notes/`) |
| **Estimate** | Our estimate, with the reasoning given; not measured |

## Today's process

**1. A student needs OpenRouter access.** The student contacts Dr. Ammar. He signs in to
OpenRouter, passes two-factor authentication, creates a key, sets its limit and sends the key
to the student by message or email (**his**). The key then sits in a chat history. Adding
several students to the same account "is hard to manage" (**his**).
Cost: about **5 minutes of his time per key** (**estimate**: sign in, two-factor code, create,
set the limit, copy, send), plus the wait until he gets to it. For 4 teams of 3 students
that is about an hour at the start of each term, and again for every new student, lost key
or limit change.

**2. A student needs a GPU.** Everyone shares one RunPod balance of $2,000 (**his**). There is
no per-student or per-team limit on it, so nothing stops one student from using everyone's
money.
Cost of one pod forgotten over a weekend (72 hours), at RunPod's prices (**measured**):

| GPU | Price per hour | 72 hours idle | Share of a team's $50 month |
|---|---|---|---|
| RTX A2000 (community) | $0.12 | $8.64 | 17% |
| RTX A6000 (community) | $0.33 | $23.76 | 48% |
| RTX A6000 (secure) | $0.59 | $42.48 | 85% |

A stopped pod still costs **$0.20 per GB per month** for its disk (**measured**), so a
forgotten pod keeps charging after it is stopped. And when the shared balance reaches $0,
**RunPod stops every running pod** (**measured**): one team's overrun halts every other
team's work too.

**3. Holding a team to $50 across both platforms.** Not possible today. OpenRouter limits one
key, RunPod limits nothing per person, and neither knows which students form a team. The
rollover he wants ($50 unused becomes $100) cannot be set either: OpenRouter's limit reset
goes back to zero each period (**measured**, `docs/notes/openrouter.md`), and RunPod has no
budgets at all. It would have to be a spreadsheet he keeps by hand.

**4. Knowing who spent what.** Money sent to students ($100 each) is not tracked at all
(**his**: "I don't really manage how they are using"). OpenRouter shows spend per key and
RunPod per pod, on two separate sites; turning that into spend per student and per team
means matching keys and pod ids to people by hand, every month (**estimate**: 30 to 60
minutes a month, more as teams grow).

**5. Noticing a problem.** A leaked key or a pod left running is found when the bill arrives,
or when RunPod stops everything at $0.

## The same case with ComputeWise

| Today | With ComputeWise |
|---|---|
| Student messages the professor, who signs in with two-factor and makes a key by hand (~5 min each) | Student clicks **Request access**; Dr. Ammar clicks **Approve**. The key is made with its limit, shown once to the student, never sent over chat |
| One shared RunPod balance, no limit per team | Each team has its own budget. A pod can't start unless the team can pay at least 1 hour of it |
| $50 per team across both platforms: not possible | One $50 budget per team covers both, checked every 5 minutes |
| Rollover by hand in a spreadsheet, if at all | Unused budget carries over automatically on the 1st, up to a cap |
| One team's overrun stops every team when RunPod hits $0 | At 100% only that team's pods stop and its keys are capped; the others keep working |
| Spend per student and team matched by hand | Spend per student, team and platform on his dashboard, and a weekly email with an AI summary |
| A forgotten pod or leaked key found on the bill | An idle pod or a key whose spend suddenly jumps is proposed for him to stop or disable; he approves in one click |

What this saves in his case: about an hour of key handling each term and 30 to 60 minutes
of matching every month (**estimates**), and, with the budgets enforced, no single forgotten
pod can take more than what is left in its own team's budget, against up to 85% of a team's
month on one weekend today (**measured** prices above).

## Limits of this case

- The times are our estimates; Dr. Ammar has not timed his process.
- Prices are RunPod's catalog on Nov 11, 2026; they change with availability.
- The four-team, $50 setup is his example; we did not observe a full term of his lab.
