# Spec layout

`sddcheck.py` reads the frontmatter, the `## Acceptance criteria` section and
the `## Behaviour that changes` section by these exact headings; the other
sections are for the people and agents who read the spec. Add sections when
the feature needs them (data shapes, error messages, research notes).

```markdown
---
feature: recipe-loop
status: draft
---

# Recipe loop

## Intent

What the feature is for and who notices when it works, in a paragraph or two.

## Non-goals

- What this feature deliberately does not do, so no chunk drifts into it.

## Acceptance criteria

- **AC-recipe-loop-1** Given a recipe with steps `["mix", "bake"]`, `run(recipe)`
  returns `["mix", "bake"]` in that order.
- **AC-recipe-loop-2** Given a recipe with no steps, `run(recipe)` returns `[]`
  and writes nothing to the log.
- **AC-recipe-loop-3** Given a step named `""`, `run(recipe)` raises
  `ValueError` whose message names the step's position (`step 2`).

## Behaviour that changes

None.

## Research and notes

What was learned while writing this spec that the build will need: an API's
measured behaviour, a constraint in the existing code, a decision and why.
```

When the feature alters existing behaviour, `## Behaviour that changes` is a
list instead of `None.`, one item per behaviour, stated as before → after:

```markdown
## Behaviour that changes

- `run(recipe)` on an unknown step: was a silent skip, now raises `KeyError`
  naming the step.
```
