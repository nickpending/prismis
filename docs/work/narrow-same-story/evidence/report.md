# Narrowing the same_story question (2026-12-23)

The shipped true criterion adds "coverage, reactions, analysis and later developments".
Rudy's definition (docs/explorations/story-pipeline.md, Grouping) is one real-world event
or announcement with its direct follow-ups.

## Inputs
- The 304 pairs labelled for the original design (docs/work/story-identity/evidence/
  samestory-report.md). Its sheet and labels were rebuilt from that session's transcript:
  227 same, 77 not, 53 borderline, as that report states. Each item was matched to its
  stored row by title and source, and read as the grouping pass reads it.
- The 123 members of the GPT-6.3 Astra and Skydive stories, each asked against every
  trusted member of its story.
- All relabelled blind, by subagents that saw no score and no wording, against
  rubric.md: S same event or a new fact about it or its terms, R a reaction it provoked,
  D a different event.

## Result (results.txt; wordings.json holds the five wordings)

304 pairs at the 0.7 threshold, R and D both negative:

| wording | precision | recall on S | Astra joins R, D | Skydive joins R, D |
|---|---|---|---|---|
| shipped | 0.808 | 0.533 | 20/20, 17/19 | 8/8, 50/53 |
| v1 (first wording) | 0.703 | 0.143 | 20/20, 10/19 | 7/8, 32/53 |
| n1 | 0.855 | 0.582 | 2/20, 1/19 | 2/8, 5/53 |
| n2 | 0.885 | 0.253 | 0/20, 1/19 | 0/8, 0/53 |
| n3 | 0.832 | 0.681 | 3/20, 1/19 | 2/8, 6/53 |

n3 is picked: precision rises over shipped and it splits the fewest follow-ups.

## What this does not show
- n3 was written after reading n1's misses, so its figures are in-sample.
- On the same sample the original labels give shipped 0.975 / 0.515 and n3 0.953 / 0.626.
  The 96% / 76% quoted for the shipped wording was weighted to all 1336 candidate pairs;
  those pairs are gone, so only sample figures are compared here.
- n3, like shipped, drops some steps of the cryptography chain that the other joins: ten
  pairs score 0.58 to 0.69 under n3 and 0.72 to 0.81 under shipped.
- "AI was cheap until we couldn't work without it" is a pricing investigation of Skydive,
  labelled S, and every wording joins it to the Skydive lead (0.72 to 0.86). What the
  narrowing removes is what it admits.

Spend: $0.22 for 4,660 asks, no errors.
