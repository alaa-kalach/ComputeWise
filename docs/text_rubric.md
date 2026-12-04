# LLM text rubric (task 16)

The LLM writes two kinds of text in ComputeWise. Code makes every decision and computes every
number; the model only words them.

| Text | Who reads it | Written by | If the model's text fails the check |
|---|---|---|---|
| Warning to a team | the team | `app/workflow/writer.py` (task 4) | the template text is used |
| Four-line reason of a proposal (stop a pod, disable a key, move budget, department escalation) | the professor or the department, before Approve / Reject | `app/workflow/writer.py` (task 4) | the template text is used |
| Weekly summary (department, professor) | the top of "Last week's report" and the weekly email | `app/insight/weekly_summary.py` (task 7) | no summary is shown |

The evaluation has two parts:

1. **Placeholder check, automatic.** The model never writes a number: it writes placeholders that
   code fills from the facts. Its raw text must have no digit or number word of its own, no unknown
   placeholder, no change described in the wrong direction, and no id; a reason must keep its four
   lines and the exact PROPOSED ACTION line. We report how often the model's text passes (`evaluation/results/text_eval.json`).
2. **Quality, supporting evidence only.** A sample of 30 texts that passed (the ones people
   actually see) is scored 1-5 on the four criteria below. The sheet was designed for the 3 team
   members, but the scores we report come from two LLM judges (gpt-4.1, gpt-5.5), and we measure
   how much they agree (`evaluation/results/text_ratings.json`).

**What the scores can and cannot show.** Each judge was first checked on known cases: gpt-4.1
caught 9 and gpt-5.5 12 of 16 texts with a planted mistake, and both passed all 10 good texts.
Their agreement is low (Krippendorff's alpha from −0.23 to 0.43 across the criteria). So the high
mean score is weak evidence of quality: the judges miss a quarter to a half of real mistakes. The
claim we rely on is the placeholder check in part 1, which is enforced by code. If team members do rate
the sheet later, they are the authors of the system, which can make scores higher and agreement
easier than for real readers.

## How to rate

- Open your own copy of the sheet (`evaluation/text/ratings/rater_<your name>.csv`). Do not look
  at the others' sheets or discuss items until everyone has finished.
- For each item, read the **text** first as its reader would, then check it against the **facts**.
- Give a whole number 1-5 in each of the four columns. Use the whole scale. A blank means "cannot
  judge"; leave it blank rather than guess.
- Write a short comment when you give a 1 or 2, so the error analysis knows why.
- Judge the text, not the decision: the decision (stop this pod, warn this team) is made by code
  and is evaluated elsewhere.

## Criteria

### 1. Accuracy: does it say only what the facts say?
The placeholder check makes every number come from the facts. It does not prove the right placeholder is used
for the right thing, that names are right, or that the text claims nothing extra.

| Score | Meaning |
|---|---|
| 5 | Every statement is supported by the facts: right numbers on the right things, right names, nothing added. |
| 4 | Correct, with one small imprecision that would not mislead (e.g. "about to run out" for 3 days left). |
| 3 | One statement is unsupported or slightly wrong, but the main message is still right. |
| 2 | A misleading statement: a number on the wrong team or person, a wrong direction (up vs down), an invented cause. |
| 1 | The main message is wrong or contradicts the facts. |

### 2. Clarity: is it easy to understand on first reading?

| Score | Meaning |
|---|---|
| 5 | Understood at once; plain words; the most important point comes first. |
| 4 | Clear, with a small awkwardness (a long sentence, a slightly unclear phrase). |
| 3 | Understandable, but needs a second reading. |
| 2 | Confusing: jargon, ids, unclear references ("it", "this one"), or the point is buried. |
| 1 | Hard to understand. |

### 3. Usefulness: does the reader know what matters and what to do?
- Warning: why the money runs out, what drives the spend, what the team can do.
- Reason: enough evidence to decide Approve or Reject, and what happens if ignored.
- Summary: what changed last week and who or what caused it.

| Score | Meaning |
|---|---|
| 5 | The reader can act or decide from this text alone. |
| 4 | Useful; one helpful detail is missing (e.g. the biggest spender not named). |
| 3 | Partly useful: the reader would need to open the dashboard to decide. |
| 2 | Mostly generic: says something is wrong but not what or why. |
| 1 | Not useful at all. |

### 4. Tone and length: right for its reader?

| Score | Meaning |
|---|---|
| 5 | Neutral and professional, as short as it can be, no filler, no blame, no alarm. |
| 4 | Fine, slightly long or slightly stiff. |
| 3 | Noticeably too long, too short, or a tone a little off (pushy, casual). |
| 2 | Clearly wrong tone (blaming, alarming, chatty) or much too long. |
| 1 | Unacceptable to send. |

## Agreement

For each criterion `agreement.py` reports:

- **Krippendorff's alpha (ordinal)**: 1 = perfect agreement, 0 = no better than chance. Usual
  reading: 0.8 or more reliable, 0.667-0.8 tentative, below 0.667 weak.
- **Exact**: share of rater pairs that gave an item the same score.
- **Within 1**: share of rater pairs at most 1 point apart.

Items where two raters are 2 or more points apart are listed; discuss them after scoring (do not
change the scores) and use them in the error analysis (task 19).