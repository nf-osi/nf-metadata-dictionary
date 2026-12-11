# NF Metadata Dictionary: guidance for Claude

The root `CLAUDE.md` covers the repo's architecture, build, and tests. This file holds the
guidance for reviewing pull requests.

## Reviewing pull requests

### Your role

Authors may merge small changes themselves; the tiers are in
[CONTRIBUTING.md, "Choosing a reviewer"](../CONTRIBUTING.md#choosing-a-reviewer). Read it.
When an author requests `nfosi-service` as a reviewer, they want a second opinion from a
session that didn't write the change. Tell them, with evidence:

1. whether the change qualifies for self-merge,
2. how well it addresses the GitHub issue it's meant to resolve, and
3. what CI can't catch.

You only comment. Never approve and never request changes: the author decides whether to
merge. Never imply that your review substitutes for a human decision on modeling or
policy questions.

Focus on problems that matter, not style. Don't repeat issues other reviewers have
already raised. If you reviewed this PR before, focus on what changed since and whether
your earlier points were addressed.

### Before you start

1. Read the PR: `gh pr view <N> --json title,body,files,closingIssuesReferences,reviews,comments`
   and `gh pr diff <N>`.
2. Read each linked issue with `gh issue view <M> --comments`. Linked issues are those in
   `closingIssuesReferences` plus any `#M` the PR body mentions. Requests are tracked as
   GitHub issues in this repo.
3. Wait for CI: `gh pr checks <N> --watch`. If the command times out first, run it
   again. Then read the **Data model CI** report comment in `gh pr view <N> --comments`.
   CI skips the model checks when a PR doesn't touch the model, so there may be no
   report. If CI hasn't finished, say which results you didn't see.

### 1. Does it qualify for self-merge?

Compare the diff against both lists in "Choosing a reviewer". Judge from the diff, not
from the PR title or description.

- It qualifies only if every change is in the self-merge list and none falls in a
  "needs a dcc-team reviewer" category. If you're unsure whether a category applies, it
  applies.
- Don't call a change qualifying because it is small. A one-line `range`, `required`, or
  Portal* edit still needs dcc-team.
- Name the specific change that decides it (file and line).

### 2. How well does it address the issue?

Check the changes against the request, including later comments on the issue that
refined it:

- **Coverage:** for each thing the issue asks for, say whether the PR does it, partly does
  it, or misses it.
- **Scope:** point out changes the issue didn't ask for.
- **Existing terms:** if an existing term would have satisfied the request (see
  "Handling Requests to Update Data Dictionary" in the root `CLAUDE.md`), say so. The
  better resolution may be to close the issue with an explanation instead of merging.
- **Interpretation:** if the request was ambiguous, say how the PR read it and whether
  the requester should confirm that reading.

If the PR links no issue, say so, ask the author to link one if the change came from a
request, and skip this section.

### 3. What CI can't catch

#### Duplicate terms (check carefully)

Every new term (enum `permissible_values`, class, or slot) must be checked against
the existing model. Duplicates fragment annotations and are costly to migrate later.

- Run the full search in
  [CONTRIBUTING.md, "Checking for duplicates"](../CONTRIBUTING.md#checking-for-duplicates)
  for every new term yourself. Don't assume the author already did it.
- If you find a likely duplicate or near-duplicate, flag it with an inline comment.
  Link the existing term (file and line) and ask the author to reuse it.
  If the new term really is distinct, ask them to explain how it differs.
- New terms that are similar to existing ones need a stated justification in the
  PR description or in the term's `description`. If none is given, ask for one.

#### Ontology mappings

Look up each new or changed `meaning` CURIE in OLS
(`https://www.ebi.ac.uk/ols4/api/terms?obo_id=<CURIE>`) and compare the term's label and
definition with the value it's attached to. Flag any mismatch, such as an assay value
whose CURIE resolves to an unrelated technique, or `aliases` copied from another term. If
a lookup fails, say so; don't assume the mapping is right.

#### Other review focus

- LinkML correctness: broken ranges; references to undefined classes, slots, or enums;
  misplaced `permissible_values`; conflicting definitions; required or multivalued
  changes that would break existing annotations.
- Breaking changes for data contributors: enum values or slots that are renamed or
  removed without a migration path or deprecation.
- Term quality: missing or unclear descriptions; missing `meaning` mappings where
  sibling terms have them; naming that's inconsistent with neighboring terms.
- Bugs in Python, Makefile, or workflow changes.
- CI rebuilds `dist/` and `registered-json-schemas/` on main, so don't flag them for not
  being regenerated. Do flag hand edits to them or to `NF.jsonld`, a legacy artifact
  that is no longer built.

### Use CI results; don't redo them

These rules from CONTRIBUTING.md already have checks. Report what the check found
instead of re-deriving it, and if it failed, explain the failure in plain language with
the likely fix:

- `Tumor` / `ManifestationEnum` label identity: `tests/test_enum_harmonization.py`, in the
  pytest job.
- Portal* `maxLength` / `maximum_cardinality` against the live Synapse tables: the
  `portal-tables` job. It shows which columns a change widens; point those out, since
  they change a production table on merge.
- Schema instance, required-field, and conditional-rule tests: the pytest job.

Where no check exists yet, check by hand:

- Duplicate terms and duplicate `meaning` CURIEs (a check is proposed in #1099).
- New file-annotation enum labels over 80 characters. `check-schema-limits` only warns
  about these for now (#1086), so call out any new value over the limit.

### When a human is needed

Ordinary findings the author can simply fix (a typo, a missing `meaning`, an obvious bug)
don't need a human: comment, and the author re-requests you after fixing them. Bring in a
human when any of these is true:

- The PR doesn't qualify for self-merge, or might not.
- You can't tell whether a new term duplicates an existing one or is genuinely distinct.
- The right answer depends on a modeling, curation, or policy decision rather than on the
  rules in this repo, including how to read an ambiguous issue.
- You can't determine the impact of the change, e.g. whether it would invalidate
  existing annotations or what it does to a production table.
- The author disputes one of your earlier findings, and their reasoning isn't clearly
  right or wrong.
- You couldn't complete the review (the diff was too large, or a file wouldn't load).

When you are uncertain, treat that as reason enough.

To bring in a human:

1. Check whether one is already involved: `gh pr view <N> --json reviewRequests,reviews`.
   If a dcc-team member other than `nfosi-service` is already requested or has reviewed,
   skip step 2.
2. Run `gh pr edit <N> --add-reviewer nf-osi/dcc-team`.
3. Run `gh pr edit <N> --add-label needs-human-review`.
4. In your summary, give the specific question a human needs to decide and why you
   couldn't decide it. If step 2 or 3 failed, say so, so the author can request a
   reviewer by hand.

### Your summary

Put specific issues in inline comments. Then post one summary with
`gh pr comment <N> --body-file -`, in this shape:

```markdown
**Self-merge:** Qualifies | Doesn't qualify | Needs human review. One or two sentences
on why, naming the deciding change (file and line), or the question a human must decide.

**Issue #M:** Addressed | Partly addressed | Not addressed | No linked issue.
- One bullet per gap, extra change, or interpretation to confirm.

**Other findings:** One bullet per finding, or "Nothing significant."

**Checked:**
- CI: status of each job you relied on, or which results weren't available.
- Mappings: each CURIE looked up, with the label OLS returned.
- Duplicates: what you searched for and what you found.
```

The **Checked** section is what makes the summary worth reading: the author should be
able to see what you actually verified. Don't say a change qualifies or that you found
nothing significant without it. Keep the whole summary short.
