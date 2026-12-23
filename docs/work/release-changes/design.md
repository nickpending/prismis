---
type: design
date: 2026-12-23
title: "Design: release-changes"
description: "Make every prismis release say what users will see differently, and stop a release that does not say it before anything is changed."
purpose: "The recorded design of the release-changes work order, read by its plan and its builders."
producer: cli:shape
---

# Design: release-changes

## Purpose

Make every prismis release say what users will see differently, and stop a release that does not say it before anything is changed.

## Form

The text for a release is one committed file, docs/releases/vX.Y.Z.md, written for users: what they will see differently and any config or migration step, or a plain sentence that there is none. packaging/homebrew/release_notes.py extends its render: it reads that file for TAG from git at TAG and puts it first in the body under '## Changes', with Delivered and the other lists after it unchanged. A leading '## Changes' heading in the file is dropped, so the body carries it once. A file that is absent from that commit, or has no line besides headings and blank lines, raises NotesError: exit 1, nothing on stdout, stderr naming the path to write and what to put in it. The generator also gets a check-only mode that applies the same rule to HEAD, where the tag does not exist yet. scripts/release.sh calls that mode in its preflight, beside the dirty-tree and existing-tag refusals and before set_version, so a refused release leaves files, commits, tags and origin untouched. The 'No changes since' line goes, since a body now always has its Changes section. The Makefile's help line for release names the file.

Acts on the gap: Gives the release flow its input for user-facing text, one file per version, and makes both the release script and the generator refuse without it.

## Size

Net product lines: +35

- extends `packaging/homebrew/release_notes.py`
- extends `scripts/release.sh`
- extends `Makefile`

## Commitments

- One rule, in release_notes.py, decides whether a release has its text; release.sh asks it and holds no copy.
- The refusal fires before release.sh writes anything.
- The published text is the text inside the tag, never an uncommitted working copy.
- The Delivered list and the other commit lists are unchanged.
- There is no flag or variable that skips the requirement.

## Sacrifices

- A release with nothing user-visible still needs a file that says so. (not a case: The price of requiring the text on every release, one line in one file.)
- The generator checks that the text exists, not that it is accurate or names a needed migration step. (not a case: A limit of a mechanical check; the text's content is the releaser's judgment.)
- The generator no longer prints notes for a range whose end has no release file, such as an earlier tag or HEAD. (not a case: No release step generates notes for a tag other than the one being cut; a failed publish retries from the saved notes file.)

## Risk

A rule that misreads a present file blocks a release until fixed; it changes nothing in the repository when it does, so the loss is time.

## Licensed by

invention
