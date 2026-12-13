---
type: design
date: 2026-12-13
title: "Design: bidi-escape-article"
description: "Tell every builder, through the one file the lane renders into mason's and badger's briefs, that Python source writes bidi-control and zero-width characters as \\uXXXX escapes, so the gate's bandit B613 failure is avoided the first time instead of discovered."
purpose: "The recorded design of the bidi-escape-article work order, read by its plan and its builders."
producer: cli:shape
---

# Design: bidi-escape-article

## Purpose

Tell every builder, through the one file the lane renders into mason's and badger's briefs, that Python source writes bidi-control and zero-width characters as \uXXXX escapes, so the gate's bandit B613 failure is avoided the first time instead of discovered.

## Form

Append a fifth article to the array in docs/constitution.json (after the `llm-providers-only-external-boundary` entry at docs/constitution.json:18), id `invisible-characters-escaped`, whose rule reads: "Python source writes every bidi-control and zero-width character as a \\uXXXX escape, never as the literal character; the escape is the identical string at runtime. The gate's bandit(.) runs Bandit with -q -ll -ii over every tracked Python file, and its B613 (trojan-source) test fails a literal bidi control: U+200F and U+202A through U+202E and U+2066 through U+2069 (measured on Bandit 1.9.4). B613 does not flag the zero-width characters U+200B, U+200C, U+200D, U+2060 and U+FEFF, but they are invisible in review, so they take the escape too. The injection check's and the publisher sanitizer's tests are where these characters appear. `uvx bandit -q -ll -ii <files>` reproduces the gate's check locally. A `# nosec B613` waiver is not the fix for a literal character: the escape is." The four existing articles stay byte-for-byte as they are.

Acts on the gap: The missing article is added to docs/constitution.json, which the lane renders into every build and review brief, so the rule the gap says is absent is present where builders read project law.

## Size

Net product lines: +4

- extends `docs/constitution.json`

## Commitments

- The rule is one new article in the project's own constitution, not CLAUDE.md, because the lane renders docs/constitution.json into the builder's and reviewer's briefs and CLAUDE.md holds none of the articles.
- The article states only what was measured: B613 fails the listed bidi controls and does not flag zero-width characters; zero-width characters are escaped for reviewability, a reason the article gives in its own words.
- The article names the gate's flags and the local reproduction command, so a builder can check a file before the gate does.
- The article directs the escape, not a `# nosec B613` waiver, because a waiver is for a finding that is wrong about the code and the escape costs nothing at runtime.

## Sacrifices

- The article cites the code points measured on Bandit 1.9.4; if a later Bandit widens B613 the list in the rule is stale until someone updates it, though the rule itself (escape them all) still holds. (not a case: A future Bandit release is not a usage case of this repository; the measurement in docs/work/bidi-escape-article/evidence/b613-codepoints.txt is on the Bandit the gate runs today (1.9.4).)
- No test or gate check refuses a literal zero-width character in Python source; the article is the only rule for them, since B613 catches the bidi controls alone. (0 of 279 every tracked Python file at 45b0452)

## Risk

Low: a wrong article misleads builders until corrected, and a malformed file makes the lane's constitution load refuse, which every later lane would hit at once; the schema validation in the criterion catches the second before merge.

## Licensed by

~/.local/share/ember/checkout/shared/constitution/schemas/articles.ts:5
