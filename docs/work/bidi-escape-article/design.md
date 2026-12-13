---
type: design
date: 2026-12-13
title: "Design: bidi-escape-article"
description: "Tell every builder, through the one file the lane renders into mason's and badger's briefs, that source in every language writes bidi-control and zero-width characters as escapes, so the gate's bandit B613 failure in Python is avoided the first time instead of discovered, and the languages whose checks catch only one kind (Swift) or neither (the web page's JavaScript) still have the rule."
purpose: "The recorded design of the bidi-escape-article work order, read by its plan and its builders."
producer: cli:shape
---

# Design: bidi-escape-article

## Purpose

Tell every builder, through the one file the lane renders into mason's and badger's briefs, that source in every language writes bidi-control and zero-width characters as escapes, so the gate's bandit B613 failure in Python is avoided the first time instead of discovered, and the languages whose checks catch only one kind (Swift) or neither (the web page's JavaScript) still have the rule.

## Form

Append a fifth article to the array in docs/constitution.json (after the `llm-providers-only-external-boundary` entry at docs/constitution.json:18), id `invisible-characters-escaped`, whose rule reads: "Source in every language writes each bidi-control and zero-width character as an escape, never as the literal character: \\uXXXX in Python, Go and JavaScript, \\u{XXXX} in Swift; the escape is the identical string at runtime. In Python the gate's bandit(.) runs Bandit with -q -ll -ii over every tracked file, and its B613 (trojan-source) test fails a literal bidi control: U+200F, U+202A through U+202E and U+2066 through U+2069 (measured on Bandit 1.9.4); `uvx bandit -q -ll -ii <files>` reproduces the check locally. B613 does not flag the zero-width characters U+200B, U+200C, U+200D, U+2060 and U+FEFF, and not every language's checks catch both kinds, but every one of them is invisible in review, so the escape is the rule even where nothing fails. The injection check's and the publisher sanitizer's tests are where these characters appear. A `# nosec B613` waiver is not the fix for a literal character: the escape is." The four existing articles stay byte-for-byte as they are.

Acts on the gap: The missing article is added to docs/constitution.json, which the lane renders into every build and review brief, so the rule the gap says is absent is present where builders read project law, for every language the project writes.

## Size

Net product lines: +4

- extends `docs/constitution.json`

## Commitments

- The rule covers source in every language, naming each language's escape form, because the hazard is the same everywhere and the gate's checks cover it unevenly: staticcheck ST1018 fails every format character in Go, swiftlint fails U+200B but not U+202E in Swift, and nothing fails a literal U+202E in the web page's JavaScript.
- The rule is one new article in the project's own constitution, not CLAUDE.md, because the lane renders docs/constitution.json into the builder's and reviewer's briefs and CLAUDE.md holds none of the articles.
- The article states only what was measured: B613 fails the listed bidi controls and does not flag zero-width characters, and not every language's checks catch both kinds (docs/work/bidi-escape-article/evidence/non-python.txt); zero-width characters are escaped for reviewability, a reason the article gives in its own words.
- The article names the gate's flags and the local reproduction command, so a builder can check a file before the gate does.
- The article directs the escape, not a `# nosec B613` waiver, because a waiver is for a finding that is wrong about the code and the escape costs nothing at runtime.

## Sacrifices

- The article cites the code points measured on Bandit 1.9.4; if a later Bandit widens B613 the list in the rule is stale until someone updates it, though the rule itself (escape them all) still holds. (not a case: A future Bandit release is not a usage case of this repository; the measurement in docs/work/bidi-escape-article/evidence/b613-codepoints.txt is on the Bandit the gate runs today (1.9.4).)
- No gate check refuses a literal zero-width character in Python source, nor a literal bidi control in Swift or in the web page's JavaScript; the article is the only rule there. (0 of 381 every tracked source file at 45b0452: 279 Python and 102 others)

## Risk

Low: a wrong article misleads builders until corrected, and a malformed file makes the lane's constitution load refuse, which every later lane would hit at once; the schema validation in the criterion catches the second before merge.

## Licensed by

~/.local/share/ember/checkout/shared/constitution/schemas/articles.ts:5
