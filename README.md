<img alt="GitHub release (latest by date)" src="https://img.shields.io/github/v/release/nf-osi/nf-metadata-dictionary?label=latest%20release&display_name=release&style=flat-square">  <img alt="GitHub Release Date" src="https://img.shields.io/github/release-date/nf-osi/nf-metadata-dictionary?style=flat-square&color=orange">  <img alt="GitHub" src="https://img.shields.io/github/license/nf-osi/nf-metadata-dictionary?style=flat-square&color=red">

### Data Model Artifacts 

The data model is compiled and released as several different artifacts using various tooling. 
We keep the main one, `NF.jsonld`, in the root of the repository, while others are availble in `dist` and `registered-json-schemas` the folder.

#### A nice table summarizing what you might want to grab for different purposes

| Artifact | Description | Generated During PRs | Committed to PRs | Updated on Main | Registered to Synapse |
| -------- | ----------- | :------------------: | :--------------: | :-------------: | :-------------------: |
| `NF.jsonld` | **Legacy.** JSON-LD artifact for schematic compatibility. No longer updated as part of the build pipeline; kept for reference but might be removed later. | ❌ | ❌ | ❌ | N/A |
| `registered-json-schemas/*.json` | JSON serializations for a subset of the data model, for native functionality with Synapse platform or wherever a JSON definition is preferred. | ✅ (validated) | ❌ | ✅ (auto-committed) | ✅ (only on [release](https://github.com/nf-osi/nf-metadata-dictionary/blob/main/.github/workflows/release-new-version.yaml)) |
| `dist/NF.yaml` | Data model as as a single LinkML-valid YAML file, useful for using LinkML tooling to create Excel spreadsheets. | ✅ (validated) | ❌ | ✅ (auto-committed) | N/A |
| `dist/NF_linkml.jsonld` | JSON-LD from LinkML, best if you want to compare/combine our model with others maintained in LinkML, e.g. see here. There are differences with the `NF.jsonld`. | ✅ (validated) | ❌ | ✅ (auto-committed) | N/A |
| `dist/NF.ttl` | Basically same as above but in Turtle format. | ✅ (validated) | ❌ | ✅ (auto-committed) | N/A |
| `dist/NF.sssom.tsv` | [SSSOM](https://mapping-commons.github.io/sssom/) mapping set of the model's ontology mappings (permissible-value `meaning:` + class/slot `*_mappings`), for FAIR reuse and cross-model term alignment. | ✅ (validated) | ❌ | ✅ (auto-committed) | N/A |
| `dist/NF.synonyms.json` | Synapse search `SynonymSet` (`org.synapse.nf-all_synonyms`) compiled from permissible-value aliases, see [dev/SYNAPSE_SEARCH.md](dev/SYNAPSE_SEARCH.md). | ✅ | ❌ | ✅ (auto-committed) | ✅ (on merge to `main`, when changed) |

**Note:** All artifacts are built and validated during PRs but not committed to avoid merge conflicts. All artifacts are automatically rebuilt and committed to `main` after merge. **JSON schemas are only registered with Synapse during versioned releases** (see [release workflow](.github/workflows/release-new-version.yaml)).

In general, .jsonld or .ttl artifacts facilate model querying and comparison if you know how to load them into compatible linked data tooling. 

#### Details about the source/processing if you need to do more than just download something

- `modules/*.yaml`: Source files. Refer to [Data Model Framework](#data-model-framework) for editing guidelines.
- `Makefile`: Scripts to build the artifacts from the source files.
- Read [dev/DEVELOPMENT.md](dev/DEVELOPMENT.md)

```mermaid
graph LR
    A[modules/*.yaml] --> L[LinkML]
    L --> J[*.json schemas]
    L --> T[NF.ttl]
    L --> LJ["NF_linkml.jsonld"]
    L --> S["NF.sssom.tsv"]

class L tools
    
    %% Legend
    subgraph Legend
        G[Files]
        H[Tools]
    end

style A fill:white,stroke:#333,stroke-width:2px;
style G fill:white,stroke:#333,stroke-width:2px;
style J fill:white,stroke:#333,stroke-width:2px;
style T fill:white,stroke:#333,stroke-width:2px;
style LJ fill:white,stroke:#333,stroke-width:2px;
style S fill:white,stroke:#333,stroke-width:2px;
style H fill:#aaf,stroke:#333,stroke-width:2px
style L fill:#aaf,stroke:#333,stroke-width:2px
```

### Maintenance and Contribution

This data model, maintained by the NF-Open Science Initative, provides standard concepts and structure to help describe and manage data and other resources on the [NF Data Portal](nf.synapse.org). 

One can reference the data model to understand things such as:
- What type of entities there are (e.g. RNA-seq files vs image files, files vs datasets)
- What metadata properties exist for these different types, to help understand and use a data resource
- What are the preferred/standard labels for something as defined by community input and our data managers (e.g. prefer "NF2-related schwannomatosis" vs the now-deprecated "Neurofibromatosis type 2")

We welcome contributions from community members, whether you are a professional data modeler, researcher, or student in the NF community.

- **Visual editor (easiest for adding terms/templates):** Run the local [NF Metadata Model Editor](https://github.com/nf-osi/linkml-model-editor#readme), a browser-based tool that reads and writes the `modules/**` source with small, repo-style diffs, live-searches ontologies to fill in `meaning:`/`source:` CURIEs, and flags coverage gaps. It lives in the `editor/` submodule, which a plain clone leaves empty, so run `git submodule update --init` first. See its [LinkML coverage](https://github.com/nf-osi/linkml-model-editor/blob/main/LINKML_COVERAGE.md).
- For those familiar with editing code source files: Learn about the data model framework below, then edit the files directly in your preferred IDE.
- Alternatively: Create an [issue](https://github.com/nf-osi/nf-metadata-dictionary/issues) regarding terms, templates, or relationships.

#### Release Procedures

Releases create versioned JSON schemas registered with Synapse.
The [release workflow](.github/workflows/release-new-version.yaml) runs on a biweekly schedule, but you don't have to wait for it: **anyone on [dcc-team](https://github.com/orgs/nf-osi/teams/dcc-team) can make an ad hoc release whenever one is needed** (e.g., a contributor is blocked waiting on a new term) by dispatching the workflow manually (option 2 below).

The workflow can be triggered two ways:

1. **On a schedule**: the 1st and 15th of each month, the workflow decides for itself whether the changes since the last release warrant one, and at what `MAJOR.MINOR`.
2. **Manual dispatch**: run the workflow from the GitHub Actions UI.
   The `version` input is optional and takes `MAJOR.MINOR` only (e.g., `11.2`); PATCH is assigned automatically from the run number.
   Supply it to release at that version immediately, skipping the release decision - this is the only way to cut a MAJOR release.
   Leave it empty to have the workflow decide exactly as it does on a schedule.
   `release_notes` is optional; when omitted, GitHub's auto-generated release notes are used.
   Set `evaluation_only` to see the decision without creating a release.

Scheduled decisions are made by Claude, which reads the commits, the changed files, and the schema versions currently registered in Synapse.
If the Anthropic API is unreachable or returns something unusable, [`utils/decide_release.py`](utils/decide_release.py) decides deterministically instead, so an outage or exhausted credits never stops the release cadence.
The deterministic path releases only when the non-automated commits since the last tag actually touch the data model (`modules/`, `rules/`, `dist/`, `registered-json-schemas/`, `header.yaml`, or the programs that build the schemas - the `Makefile` and `utils/gen-json-schema-class.py`), so docs, CI, or tooling churn alone does not burn a schema version.
It only ever proposes a MINOR bump, so a MAJOR release needs a manual dispatch with an explicit version.
There is no switch to flip: the workflow calls the API on every run and resumes using it as soon as it answers again.
Each run's step summary records which path decided, and why.

The workflow:
- Copies schemas from `registered-json-schemas/` to a temp directory
- Appends the version to each schema's `$id` (e.g., `org.synapse.nf-template` → `org.synapse.nf-template-1.2.3`)
- Registers versioned schemas with Synapse
- Creates/updates the GitHub release with a tarball of versioned schemas

Version format follows [semantic versioning](https://semver.org): `vMAJOR.MINOR.PATCH`

### Data Model Framework

The data model is maintained in **[LinkML](https://linkml.io/linkml/)**, a YAML-based modeling language, and compiled to **JSON Schema** for native validation on the Synapse platform.
This subset of LinkML should be easy to get started with.

#### The 10-minute Intro

The data model primarily models different types of biological data and patients/samples and uses templates that collects information for these entities. 
(It may helpful to also read about [Entity-Relation Model](https://en.wikipedia.org/wiki/Entity%E2%80%93relationship_model).)

To do this the building blocks are:

| LinkML term        | Note | Legacy Schematic Note |
| ------------------ | ---- |----------------------|
| Class              | Also known as "template" | Corresponds to "Component"; schematic used this to generate a "manifest" |
| Slot               | Also known as "property"; the range can be typical types (string, int, etc.) or enumerations (below) | Schematic called these "attributes" |
| Enum (enumeration) | Also known as "controlled values" | Schematic called these "valid values" |

Classes depend on slots being defined, and some slots depend on enumerated values being defined. 
If a class uses a slot that is not defined, the model will error when trying to build; and same with a slot that uses an enumeration.
Slots can be reused across classes; and same with enumerations for slot. 
For example, `unit` can be reused across any class entities that needs to capture unit information.

#### Classes

Classes have slots (properties). 
Templates (classes) are grouped under `modules/Template`, and reusable slot bundles (mixins) live in `modules/Mixin/`. 
Classes can be built upon, so subclasses inherit properties from a parent class. 

##### Example: Base patient class

Here is an small-ish base class definition for a patient:

```
  PatientTemplate:
    is_a: Template
    description: >
      Template for collecting *minimal* individual-level patient data. 
    slots:
    - individualID
    - sex
    - age
    - ageUnit
    - species # should be constrained to human
    - diagnosis
    - nf1Genotype
    - nf2Genotype
    annotations:
      requiresComponent: ''
      required: false
```

#### Slots

Slots have a range, which can be a basic data type such as "string" and "integer", or a set of controlled values (see Enum). 
If the range of a slot is not explicit defined, it defaults to "string" (basically free text).
All slots are in the file `modules/props.yaml`. 

##### Example slots

```
slots:
  #...more above
  specimenType:
    description: Association with some tissue (a mereologically maximal collection of cells that together perform physiological function).
    range: SpecimenTypeEnum # Take a look at SpecimenTypeEnum below
    required: false
  title:
    description: Title of a resource.
    meaning: https://www.w3.org/TR/vocab-dcat-3/#Property:resource_title
    required: true
  # ...more below
```

Here, `required` defines globally whether this slot *must* be filled out. 
For example, `specimenID` is required, and is included for assay data class definitions that involve a specimen. 
For that reason, it is not included at all in individual-level assay data (e.g. behavioral/psychological data). 
Note: In situations where "the data meets the template", issues with a required slot might indicate that the template being used doesn't actually "fit" the type of data/entity, and an additional one needs to be defined.  

##### Validation rules

Validation constraints are expressed using native **LinkML rules** (preconditions/postconditions) and enforced at submission time via **JSON Schema** on the Synapse platform. See the [Conditional slot dependencies](#conditional-slot-dependencies-linkml-rules) section below for examples.

##### Conditional slot dependencies (LinkML rules)

Some slots require other slots to be present when they have values. These dependencies are now enforced using [LinkML rules](https://linkml.io/linkml/schemas/advanced.html) with preconditions and postconditions.

**Example:** If `age` is provided, `ageUnit` must also be provided.

```yaml
BiologicalAssayDataTemplate:
  slots:
    - age
    - ageUnit
  rules:
    - description: If age is provided, ageUnit must be provided
      preconditions:
        slot_conditions:
          age:
            value_presence: PRESENT
      postconditions:
        slot_conditions:
          ageUnit:
            value_presence: PRESENT
```

#### Enum

An enumeration is a set of controlled values. 
Enums are in most of the files under `modules`: everything except `modules/Template`, `modules/Mixin` and `props.yaml`.

##### Example: SpecimenType enumeration

```
enums:
  SpecimenTypeEnum:
    permissible_values:
      cerebral cortex:
        description: The outer layer of the cerebrum composed of neurons and unmyelinated nerve fibers. It is responsible for memory, attention, consciousness and other higher levels of mental function.
        meaning: BTO:0000233
      bone marrow:
        description: The soft, fatty, vascular tissue that fills most bone cavities and is the source of red blood cells and many white blood cells.
        meaning: BTO:0000141
     #...more below
```


##### Example: Boolean enumeration (commonly reused) 

```
enums:
  BooleanEnum: 
    description: 'Boolean values as Yes/No enums'
    permissible_values:
      'Yes':
        description: 'True'
      'No':
        description: 'False'
```

#### General meta to describe classes, slots, and enums

Aside from meta specific to each type (class, slot, or enum) above, terms have common meta, where the most prominent are summarized here:

- `description`: Description to help understand the term.
- `meaning`: This is a highly recommended and should be an **ontology URI that the term maps to**.
- `source`: This can be used to supplement `meaning`, but it's most often used when an ontology URI does not exist.
  It provides a reference such as a publication. For example, a very novel assay might not have a real ontology concept yet but will likely be described in a paper.
- `notes`: Internal editor notes.
- `deprecated`: Free text marking the term or permissible value as superseded, naming what to use instead.
  Terms are deprecated rather than renamed or deleted, because a rename invalidates every existing annotation that uses the old label.
  A deprecated permissible value is still emitted into the generated JSON Schema, so existing annotations stay valid; removal happens later, at a major release.
  See [CONTRIBUTING.md](CONTRIBUTING.md#guidelines-for-modifying-existing-terms).


### Steps to contribute to the Metadata Dictionary: 

1. Create a new [branch](https://github.com/nf-osi/nf-metadata-dictionary/branches) in the NF-metadata-dictionary repository. (example: `patch/add-attribute`)
2. Find the yaml file in the new branch where the attribute belongs. The components of the data model are organized in the folder labeled [modules](https://github.com/nf-osi/nf-metadata-dictionary/tree/main/modules). Edit it and commit only your `modules/` change; don't commit `dist/` or `registered-json-schemas/`, which are rebuilt automatically after merge.

3. Create a [pull request (PR)](https://github.com/nf-osi/nf-metadata-dictionary/compare) to merge the branch to "main". Small changes can be self-merged; anything substantive needs a reviewer from https://github.com/orgs/nf-osi/teams/dcc-team. You can also request `nfosi-service` to get a summary from Claude before you merge. See [Choosing a reviewer](CONTRIBUTING.md#choosing-a-reviewer). Creating the PR will:

   i. Build and validate all artifacts (JSON schemas, LinkML outputs, etc.) from the module source files.
   **Artifacts are not committed to the PR to avoid merge conflicts, but will be automatically rebuilt and committed to main after merge.**

   ii. Run tests to make sure all looks good/generate previews. After some minutes, test reports will appear in the PR including artifact build status, schema validation, and test results. Note: Trivial changes can skip tests by labeling the PR with https://github.com/nf-osi/nf-metadata-dictionary/labels/skip%20tests.

4. For a self-merge, merge into `main` once CI passes. Otherwise, the reviewer might suggest changes; once approved, the reviewer will merge into `main`.

5. You should see the update [in the docs](https://nf-osi.github.io/nf-metadata-dictionary) after merge, but *versioned* data model releases happen approximately at beginning and middle of the month (anyone on dcc-team can also cut an ad hoc release; see [Release Procedures](#release-procedures)); contributions should be mentioned in the release notes of the next release.


### Further Information

#### Building Locally
To build locally you need [LinkML](https://linkml.io/linkml/), `make`, `yq`, and `jq`. See [dev/DEVELOPMENT.md](dev/DEVELOPMENT.md) for setup details.

#### Testing

See [dev/DEVELOPMENT.md](dev/DEVELOPMENT.md#local-testing) for how to run tests and add new test cases.

#### Help

For questions or to get help contributing a term, [please create an issue](https://github.com/nf-osi/nf-metadata-dictionary/issues).

#### License

The "collection" of metadata terms in this repository is made available under a CC0 license. The individual terms and their definitions may be subject to other (permissive) licenses, please see the source for each metadata term for details. 
