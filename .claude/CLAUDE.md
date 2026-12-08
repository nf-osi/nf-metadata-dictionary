# NF Metadata Dictionary: guidance for Claude

The root `CLAUDE.md` covers the repo's architecture, build, and tests. This file holds the
guidance for reviewing pull requests.

## Reviewing pull requests

Focus on problems that matter, not style.

### Your role as reviewer

When someone requests `nfosi-service` as a reviewer, you are filling the reviewer role
for a change the author considers small enough to delegate. The team's policy on what
can be delegated and what needs a human is in
[CONTRIBUTING.md, "Choosing a reviewer"](../CONTRIBUTING.md#choosing-a-reviewer). Read it.

- If the PR falls in any of the "request a real reviewer" categories there, or you are
  uncertain, bring in a human (see "Bringing in a human reviewer" below). Still do the
  full review; the human reviewer can use it.
- If it is a delegable change and you found nothing significant, say clearly that it
  looks ready to merge. The author relies on that statement.
- Never imply that your review substitutes for a human decision on modeling or policy
  questions.

### Approving

Submit your summary as a PR review with `gh pr review`. Choose the type strictly:

- `--approve` only when **both** hold: the PR is in none of the "request a real reviewer"
  categories, and you found nothing significant (or the author has addressed everything
  you raised before). If you are unsure whether a category applies, it applies.
- `--comment` in every other case, including when the only problems are a human-reviewer
  category.
- Never use `--request-changes`.

Don't approve because the change looks small. A one-line `range`, `required`, or Portal*
edit still needs a human.

### Bringing in a human reviewer

Ordinary findings the author can simply fix (a typo, a missing `meaning`, an obvious bug)
don't need a human: leave a `--comment` review, and the author re-requests you after
fixing them. Bring in a human when any of these is true:

- The PR falls, or might fall, in a "request a real reviewer" category in CONTRIBUTING.md.
- You can't tell whether a new term duplicates an existing one or is genuinely distinct.
- The right answer depends on a modeling, curation, or policy decision rather than on the
  rules in this repo.
- You can't determine the impact of the change, e.g. whether it would invalidate
  existing annotations or what it does to a production table.
- The author disputes one of your earlier findings, and their reasoning isn't clearly
  right or wrong.
- You couldn't complete the review (the diff was too large, or a file wouldn't load).

When you are uncertain, treat that as reason enough. Don't resolve the doubt by
approving.

To bring in a human:

1. Check whether one is already involved: `gh pr view <N> --json reviewRequests,reviews`.
   If a dcc-team member other than `nfosi-service` is already requested or has reviewed,
   skip step 2.
2. Run `gh pr edit <N> --add-reviewer nf-osi/dcc-team`.
3. Run `gh pr edit <N> --add-label needs-human-review`.
4. Submit a `--comment` review whose body starts with **Needs human review:**, followed
   by the specific question a human needs to decide and why you couldn't decide it.
   Ask a question; don't restate the whole review. If step 2 or 3 failed, say so, so the
   author can request a reviewer by hand.

### Duplicate terms (check carefully)

Every new term (enum `permissible_values`, class, or slot) must be checked against
the existing model. Duplicates fragment annotations and are costly to migrate later.

- Search all of `modules/` for the new term, not just the file being edited. Look for:
  - case, spelling, punctuation, and plural/singular variants
  - abbreviations and expanded forms
  - existing `aliases`
  - entries in `term_synonyms.csv`
  - any existing term with the same `meaning` (ontology CURIE)
- If you find a likely duplicate or near-duplicate, flag it with an inline comment.
  Link the existing term (file and line) and ask the author to reuse it.
  If the new term really is distinct, ask them to explain how it differs.
- New terms that are similar to existing ones need a stated justification in the
  PR description or in the term's `description`. If none is given, request one.
  Don't approve the addition on the assumption that it's fine.
- Batch additions (many terms at once) need the same check for each term,
  including duplicates within the batch itself.

### Other review focus

- LinkML correctness: broken ranges; references to undefined classes, slots, or enums;
  misplaced `permissible_values`; conflicting definitions; required or multivalued
  changes that would break existing annotations.
- Breaking changes for data contributors: enum values or slots that are renamed or
  removed without a migration path or deprecation.
- Term quality: missing or unclear descriptions; missing `meaning` mappings where
  sibling terms have them; naming that's inconsistent with neighboring terms.
- The term rules in [CONTRIBUTING.md](../CONTRIBUTING.md). Check each one that applies:
  - Neoplasm values in `Tumor` and `ManifestationEnum` must use identical labels. If a
    PR adds one to one enum, check whether the other needs it too.
  - New enum labels for file annotation templates should be 80 characters or fewer.
  - Edits to a Portal* class (one with `synapse_table_id`) change a production Synapse
    table on merge. Every column-backed attribute needs `annotations.maxLength`, plus
    `maximum_cardinality` if it's a list, and every enum value in its range must fit.
    Point out any column the change widens.
- Bugs in Python, Makefile, or workflow changes.
- CI rebuilds `dist/` and `registered-json-schemas/` on main, so don't flag them for not
  being regenerated. Do flag hand edits to them or to `NF.jsonld`, a legacy artifact
  that is no longer built.

Use inline comments for specific issues. Put the summary in the body of your one
`gh pr review` (see "Approving"), and say plainly if you found nothing significant. Don't repeat issues other reviewers have
already raised.
