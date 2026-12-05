# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

**Read [CONTRIBUTING.md](CONTRIBUTING.md) before editing `modules/`.** It holds the rules for
people and agents alike: deprecating rather than renaming values, tumorType/manifestation label
identity, the 80-character limit for new file annotation enum labels, and the rules for Portal*
classes, whose edits change production Synapse tables on merge (see "Portal* classes and their
Synapse tables").

## Architecture Overview

This is the **NF Metadata Dictionary** - a LinkML-based data model for the Neurofibromatosis community that compiles to multiple formats including RDF/Turtle, SSSOM mappings, and JSON schemas for Synapse platform validation.

**Key Components:**
- `modules/`: LinkML YAML source files organized by domain (Sample, Assay, Data, etc.)
- `dist/`: LinkML-generated artifacts - `NF.yaml` (merged model), `NF.ttl` (RDF), `NF.sssom.tsv` (mapping set), `NF.synonyms.json` (Synapse search SynonymSet)
- `registered-json-schemas/`: JSON schemas for Synapse platform validation
- `NF.jsonld`: Legacy schematic artifact. Still tracked and still referenced by `config.yml`, but **no longer built** - there is no Makefile target and `retold` has been removed from the repo. Model changes do not reach it.

**Data Model Structure:**
- **Classes**: Templates for data collection (in `modules/Template/`)
- **Mixins**: Reusable slot/rule bundles shared across templates (in `modules/Mixin/`). Kept out
  of `modules/Template/` because they are not templates: tooling that enumerates templates
  (`utils/gen-json-schema-class.py`, `docs/build.mjs`) skips classes marked `mixin: true`, so a
  mixin is never registered with Synapse or listed on the docs site.
- **Slots**: Properties/attributes (in `modules/props.yaml`) 
- **Enums**: Controlled vocabularies (in domain-specific modules)

Note: the build glob in the Makefile (`modules/**/*.yaml`) runs under `sh`, where `**` behaves as
`*` -- it only matches one level deep. A new module file must live in a subdirectory of `modules/`
or it will be silently dropped from the merged model.

## Common Development Commands

### Build the data model:
```bash
make all              # Build all artifacts: dist/NF.yaml, dist/NF.ttl, dist/NF.sssom.tsv, dist/NF.synonyms.json
make NF.yaml          # Build merged LinkML YAML (dist/NF.yaml)
make NF.ttl           # Build RDF/Turtle (dist/NF.ttl)
make NF.sssom.tsv     # Build SSSOM mapping set (dist/NF.sssom.tsv)
make NF.synonyms.json # Compile aliases into the search SynonymSet (dist/NF.synonyms.json)
make linkml_jsonld    # Build LinkML JSON-LD variant (dist/NF_linkml.jsonld)
```

Notes:
- Target names don't match their output paths (target `NF.ttl` writes `dist/NF.ttl`), so they always
  run. But the `make dist/NF.yaml` line inside `NF.ttl`/`NF.sssom.tsv`/`NF.synonyms.json` is a no-op whenever
  `dist/NF.yaml` already exists (there is no rule for that path). Run `make all` after editing
  `modules/`, or those targets will consume a stale merged YAML.
- Artifact diffs are sensitive to your local LinkML version. CI rebuilds `dist/` on merge to main,
  so don't commit locally-built artifacts.
- Don't add AI co-commit asides in commit messages.

### Testing:
```bash
# Run the whole suite -- `pytest tests/` collects exactly what CI runs
pytest tests/

# Run one file
pytest tests/test_schema_instances.py -q
```

Several tests (`test_schema_instances`, `test_toplevel_properties`,
`test_schema_escape_hatches`) read the generated schemas in `registered-json-schemas/`,
not `modules/`. Locally those files are whatever was last committed from main, so after
editing `modules/` you must regenerate before they mean anything:

```bash
make -B
python utils/gen-json-schema-class.py --skip-validation   # or --class <Class> for one
```

`--skip-validation` avoids the Synapse dry-run round-trip, which needs
`SYNAPSE_AUTH_TOKEN`. CI does this regeneration for you in the `build` job.

### Development utilities:
```bash
# Extract synonyms from term_synonyms.csv
python utils/extract_synonyms.py

# Inject synonyms into model
python utils/inject_synonyms.py

# Sync model systems data
python utils/sync_model_systems.py

# Generate and validate JSON schemas for all classes
python utils/gen-json-schema-class.py

# Register JSON schemas with Synapse (after merge)
python utils/register-schemas.py
```

## Development Workflow

1. **Edit source files** in `modules/` (never edit generated artifacts in `dist/` directly)
2. **Build artifacts** with `make all`
3. **Regenerate schemas** with `python utils/gen-json-schema-class.py --skip-validation`, then **test** with `pytest tests/`
4. **Create PR** - automated builds and tests will run

## LinkML Framework Guidelines

**Classes**: Defined in `modules/Template/`, inherit from base `Template` class. Use `abstract: true` for base classes not meant for direct use.

**Slots**: All defined in `modules/props.yaml`. Include:
- `description`: Clear explanation of the property
- `range`: Data type or enum reference
- `required`: Whether the field is mandatory
- `meaning`: Ontology URI mapping (highly recommended)

**Conditional validation**: Use LinkML `rules:` blocks on the template or mixin class, which
`gen-json-schema` turns into JSON Schema `if`/`then`:
```yaml
rules:
- description: The listed fields are required only for experimentalData.
  preconditions:
    slot_conditions:
      resourceType:
        equals_string: experimentalData
  postconditions:
    slot_conditions:
      assay:
        value_presence: PRESENT
```
Don't use schematic-style `validationRules` / `requiresDependency` annotations: nothing in the
model uses them any more, and the Makefile strips every annotation except `maxLength` from
`dist/NF.yaml`, so they would never reach a schema.

**Enums**: Controlled vocabularies with `permissible_values`. Include `meaning` for ontology mappings.

## Important Files

- `config.yml`: Schematic configuration (its `model.location` still points at the unbuilt `NF.jsonld`)
- `rules/super_rules.json`: Only used by `make Superdataset`, which merges it into
  `PortalDataset.json` to build `Superdataset.json`. Template conditional rules live in `modules/`.
- `term_synonyms.csv`: Synonym mappings for terms
- `Makefile`: Build automation scripts

## Tools and Dependencies

- **LinkML**: Core modeling framework and code generation (`gen-rdf`, `gen-sssom`, `gen-jsonld`, `gen-excel`)
- **schematic**: Sage Bionetworks validation framework. Not a build or test dependency --
  nothing in this repo installs or runs it. `config.yml`, `NF.jsonld` and the `requiresComponent`
  / `required` annotations on templates are leftovers from when it consumed the model.
- **yq**: YAML processing for build pipeline
- **jq**: JSON processing utilities

## Working with Synapse Integration

The model generates JSON schemas for Synapse platform validation. Key considerations:
- Schemas must be registered in Synapse before use -- use `registered-json-schemas` artifacts
- `$refs` are supported for definitions within schemas or to other registered schemas
- If-then-else conditions enable dynamic schema behavior and default value materialization based on field values
- Use `registered-json-schemas/` output for Synapse binding schema to entities
- `ifabsent` is a model-level declaration only. `gen-json-schema` does not emit it as a JSON
  Schema `default`, so no `ifabsent` value in this model reaches Synapse and none is materialized
  on validation. Don't rely on it to satisfy a conditional rule -- a slot with `ifabsent` still
  counts as absent unless the curator supplies it. More generally, treat anything specified in
  the LinkML model as a statement of intent that downstream apps and tooling may or may not
  implement.
- Portal* classes carry `annotations.synapse_table_id` and are the spec for those production
  tables. Every column-backed attribute needs `annotations.maxLength`, plus `maximum_cardinality`
  if it's a list. Raising a limit widens the live column on merge, and lowering one is blocked if
  current values don't fit. The `portal-tables` CI job checks this before merge. Details are in
  CONTRIBUTING.md.
- String length limits: LinkML has no metaslot for them, so they are written as
  `annotations: {maxLength: N}` on a slot or attribute. `maxLength` is the one annotation the
  Makefile keeps in `dist/NF.yaml`, and `utils/gen-json-schema-class.py` emits it as JSON Schema
  `maxLength` (on `items` for multivalued slots). List sizes use LinkML's own
  `maximum_cardinality`, which is emitted as `maxItems`.
- To check generated schemas against Synapse locally (a `dryRun` POST to
  `/schema/type/create/async/start`), generate them with CI's `linkml==1.8.1` on Python 3.10.
  Newer LinkML emits `"type": ["array", "null"]`, which Synapse rejects, and `pytest` won't
  catch it.

## Handling Requests to Update Data Dictionary

**Synonyms and close matches:**
- Don't add synonyms as separate entries if a suitable term already exists
- Examples: 
  - "transwell" → use existing "Migration Assay"
  - "xlsx" → use existing "excel" format (covers .xlsx and .xls extensions)

**When to add vs. use existing:**
- **Add new terms:** genuinely new assay types, file formats, or concepts not covered by existing entries
- **Use existing:** synonyms, methods/techniques for existing assays, format variations already covered by broader terms

**Issue resolution guidance:**
- Document in the relevant issue why existing terms fulfill the request
- Example: "Existing 'excel' format already covers xlsx"
- Close tickets with explanation rather than making unnecessary additions to prevent dictionary bloat

## Handling Requests to Generate Templates or Validate With Data Dictionary
- The templates curators use are the JSON schemas in `registered-json-schemas/`, registered in
  Synapse as `org.synapse.nf-<lowercased class name>` (e.g. `org.synapse.nf-rnaseqtemplate`).
  Templates annotated `templateUsage: internal` (the Portal* classes) are for the DCC, not
  contributors.
- Check manifest data against the matching registered schema. If no template fits, advise
  whether an existing one should be extended or a new one created.  
