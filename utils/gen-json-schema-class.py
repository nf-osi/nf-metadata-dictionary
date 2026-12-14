#!/usr/bin/env python3

import yaml
import json
import time
import os
import argparse
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from pathlib import Path
import jsonref
import synapseclient
from collections import OrderedDict

# linkml is imported lazily inside the generation helpers, NOT at module scope.
# tests/test_toplevel_properties.py and tests/test_folder_schema_exemption.py exec this
# file to reach process_schema(), and their CI jobs install neither linkml nor its
# dependency tree. A module-level import makes those two jobs fail at collection.


FILE_ENTITY_CONCRETE_TYPE = "org.sagebionetworks.repo.model.FileEntity"
FOLDER_CONCRETE_TYPE = "org.sagebionetworks.repo.model.Folder"


def is_file_based_template(schema_yaml_path, cls_name):
    """Return whether ``cls_name`` inherits from ``FileBasedTemplate``."""
    if not schema_yaml_path:
        return False

    schema_data = _load_shared_yaml(schema_yaml_path)
    classes = schema_data.get("classes", {})
    current = cls_name
    seen = set()

    while current and current not in seen:
        if current == "FileBasedTemplate":
            return True
        seen.add(current)
        current = classes.get(current, {}).get("is_a")

    return False


# Keywords that can *demand* something of an entity, and so must not apply to a
# folder: the applicators because they carry the conditional `required` blocks
# generated from `rules:`, and the rest because they constrain the object as a
# whole.
#
# `required` is deliberately NOT guarded. It is the only signal the Synapse
# Curator grid reads to mark a column with `*`, and it only reads it at the top
# level, so guarding it left every NF template with no required-field indicator
# at all. See tests/test_toplevel_properties.py for the top-level contract.
#
# The cost is that a folder reached by the binding is now asked for the
# unconditionally required fields and reports invalid. That is confined to the
# small `required` list a file-based template carries (`fileFormat`,
# `resourceType`); every field relaxed under #825 stays inside the guarded
# applicators below and still does not apply to folders.
GUARDED_KEYWORDS = {
    "allOf", "anyOf", "oneOf", "not",
    "patternProperties", "additionalProperties", "minProperties", "maxProperties",
    "dependencies", "propertyNames",
}


def exempt_folders(schema):
    """Exempt Synapse folders from a file-based template's *conditional* requirements.

    A schema bound to a folder is also evaluated against that folder's children,
    including child folders.  A folder does not hold file metadata such as
    ``fileFormat`` or ``resourceType``, so it should not be asked for any.  Every
    other entity the binding reaches still has to comply -- a ``Link`` standing in
    for a file is curated like the file it points at, so exempting it would leave
    a hole in the validation.

    Top-level ``required`` is no longer part of that exemption.  The Curator grid
    marks a column ``*`` from top-level ``required`` and nothing else, so guarding
    it meant no template ever showed a required-field indicator.  Folders reached
    by a binding therefore report invalid against the handful of unconditionally
    required fields; the ``resourceType``-gated fields relaxed under #825 remain
    inside the guarded applicators and still never apply to a folder.

    The condition is stated as "not a folder" rather than "is a FileEntity" so an
    entity that declares no ``concreteType`` -- a manifest row under test, an
    upload in flight -- matches vacuously and stays subject to the requirements.

    `type` and `properties` stay at the top level because Synapse and downstream tools expect them there.
     This does not make folders invalid: folders are objects too, and properties only constrains fields that are present.
    """
    file_constraints = {
        key: schema.pop(key)
        for key in list(schema)
        if key in GUARDED_KEYWORDS
    }

    if not file_constraints:
        return

    schema["allOf"] = [{
        "if": {
            "properties": {
                "concreteType": {"not": {"const": FOLDER_CONCRETE_TYPE}}
            }
        },
        "then": file_constraints,
    }]

# One parsed copy of the merged model, shared by every class we generate.
#
# This used to shell out to the `gen-json-schema` CLI once per class, which meant 62 cold
# Python interpreters each re-parsing the 675KB dist/NF.yaml on a 2-vCPU runner.  Loading
# the schema once and reusing it is ~3x faster per class locally and more than that in CI,
# where interpreter and linkml import startup dominate.
#
# Reuse is safe: the generator does not mutate the SchemaDefinition it is handed.  There is
# a test for that (tests/test_generator_equivalence.py) because it is a property of linkml,
# not something this file controls.
_SHARED_SCHEMA = None
_SHARED_YAML = None


def _load_shared_schema(schema_yaml_path):
    global _SHARED_SCHEMA
    if _SHARED_SCHEMA is None:
        from linkml_runtime.utils.schemaview import load_schema_wrap
        _SHARED_SCHEMA = load_schema_wrap(str(schema_yaml_path))
    return _SHARED_SCHEMA


def _load_shared_yaml(schema_yaml_path):
    """Parsed dist/NF.yaml, cached.

    is_file_based_template() and get_class_property_order() each used to re-read and
    re-parse the 675KB merged model for every class, so a 63-class run parsed it 126
    times on top of the generator's own load.
    """
    global _SHARED_YAML
    if _SHARED_YAML is None:
        try:
            from yaml import CLoader as Loader
        except ImportError:
            from yaml import Loader
        with open(schema_yaml_path, 'r') as f:
            _SHARED_YAML = yaml.load(f, Loader=Loader)
    return _SHARED_YAML


def _worker_init(schema_yaml_path):
    """Warm both caches once per worker process."""
    _load_shared_schema(schema_yaml_path)
    _load_shared_yaml(schema_yaml_path)


def _worker_generate(cls_name, schema_yaml_path, version, out_dir):
    """Generate, post-process and write one class's schema. Runs in a worker process.

    Returns (cls_name, ok, changed). `changed` compares against whatever was already on
    disk, which on a PR runner is the copy committed from main.
    """
    try:
        schema_str = generate_raw_schema(schema_yaml_path, cls_name)
        if not schema_str:
            return cls_name, False, False
        raw_schema = json.loads(schema_str)
        final_schema = process_schema(raw_schema, cls_name, version, schema_yaml_path)
        output_file = Path(out_dir) / f"{cls_name}.json"
        rendered = json.dumps(final_schema, indent=2)
        previous = output_file.read_text() if output_file.exists() else None
        output_file.write_text(rendered)
        return cls_name, True, rendered != previous
    except Exception as e:
        print(f"  ❌ {cls_name}: {type(e).__name__}: {e}")
        return cls_name, False, False


def generate_raw_schema(schema_yaml_path, cls_name):
    """Generate the raw JSON Schema for one class.

    Equivalent to:
        gen-json-schema --top-class <cls> --inline --no-metadata --not-closed <yaml>
    """
    from linkml.generators.jsonschemagen import JsonSchemaGenerator

    generator = JsonSchemaGenerator(
        _load_shared_schema(schema_yaml_path),
        top_class=cls_name,
        inline=True,
        metadata=False,
        not_closed=True,
    )
    return generator.serialize()

def get_class_property_order(schema_yaml_path, cls_name):
    """Get the property order from the original YAML schema."""
    try:
        # Key order is preserved: dicts are insertion-ordered and the cached parse
        # uses the same loader.
        schema_data = _load_shared_yaml(schema_yaml_path)

        classes = schema_data.get('classes', {})
        cls_def = classes.get(cls_name, {})

        # Check if properties are defined in 'attributes' (PortalDataset style)
        if 'attributes' in cls_def:
            return list(cls_def['attributes'].keys())
        # Otherwise check for 'slots' (Template style).  Slots contributed by a
        # mixin are not in the class's own list, so expand them explicitly --
        # otherwise they fall through to the alphabetical tail in
        # reorder_properties() and the curator sees them last.
        elif 'slots' in cls_def:
            order = list(cls_def['slots'])
            seen = set(order)

            def add_mixin_slots(name, visited):
                if name in visited:
                    return
                visited.add(name)
                mixin_def = classes.get(name, {})
                # A mixin may itself be composed of mixins; take those first so
                # the more general fields lead.
                for nested in mixin_def.get('mixins', []):
                    add_mixin_slots(nested, visited)
                for slot in mixin_def.get('slots', []):
                    if slot not in seen:
                        seen.add(slot)
                        order.append(slot)

            visited = set()
            for mixin in cls_def.get('mixins', []):
                add_mixin_slots(mixin, visited)

            return order

        return []
    except Exception as e:
        print(f"Warning: Could not determine property order for {cls_name}: {e}")
        return []

def _annotation_value(slot_def, tag):
    """Return annotation `tag` from a raw slot/attribute dict, or None.

    Annotations appear in the merged YAML either as a bare scalar (`maxLength: 50`)
    or in LinkML's expanded form (`maxLength: {tag: maxLength, value: 50}`).
    """
    annotations = (slot_def or {}).get('annotations') or {}
    value = annotations.get(tag)
    if isinstance(value, dict):
        value = value.get('value')
    return value


def get_class_max_lengths(schema_yaml_path, cls_name):
    """Map property name -> maxLength from `annotations.maxLength` in the model.

    LinkML has no string-length metaslot, so the length limit is carried as an
    annotation. The nearest definition wins: the class's own slot_usage and
    attributes, then its mixins and is_a ancestors, then the top-level slot.
    """
    schema_data = _load_shared_yaml(schema_yaml_path)
    classes = schema_data.get('classes', {}) or {}
    slots = schema_data.get('slots', {}) or {}

    lineage, visited = [], set()

    def walk(name):
        if not name or name in visited:
            return
        visited.add(name)
        cls_def = classes.get(name) or {}
        lineage.append(cls_def)
        for mixin in cls_def.get('mixins', []) or []:
            walk(mixin)
        walk(cls_def.get('is_a'))

    walk(cls_name)

    max_lengths = {}
    for slot_name, slot_def in slots.items():
        value = _annotation_value(slot_def, 'maxLength')
        if value is not None:
            max_lengths[slot_name] = int(value)
    # Apply farthest ancestor first so nearer definitions overwrite it.
    for cls_def in reversed(lineage):
        for section in ('attributes', 'slot_usage'):
            for slot_name, slot_def in (cls_def.get(section) or {}).items():
                value = _annotation_value(slot_def, 'maxLength')
                if value is not None:
                    max_lengths[slot_name] = int(value)
    return max_lengths


def apply_max_lengths(properties, max_lengths):
    """Set JSON Schema maxLength on each property; on `items` for array properties."""
    for prop_name, max_length in max_lengths.items():
        prop_schema = properties.get(prop_name)
        if not isinstance(prop_schema, dict):
            continue
        target = prop_schema.get('items') if isinstance(prop_schema.get('items'), dict) else prop_schema
        target['maxLength'] = max_length


def reorder_properties(properties, property_order):
    """Reorder properties dict based on specified order."""
    if not property_order or not properties:
        return properties

    ordered = OrderedDict()

    # First add properties in the specified order
    for prop in property_order:
        if prop in properties:
            ordered[prop] = properties[prop]

    # Then add any remaining properties not in the order list (alphabetically)
    for prop in sorted(properties.keys()):
        if prop not in ordered:
            ordered[prop] = properties[prop]

    return dict(ordered)

def process_schema(raw_schema, cls_name, version=None, schema_yaml_path=None):
    """Process and clean the JSON schema."""
    # Set metadata with optional version
    if version:
        raw_schema["$id"] = f"https://repo-prod.prod.sagebase.org/repo/v1/schema/type/registered/org.synapse.nf-{cls_name.lower()}-{version}"
    else:
        raw_schema["$id"] = f"https://repo-prod.prod.sagebase.org/repo/v1/schema/type/registered/org.synapse.nf-{cls_name.lower()}"
    raw_schema["title"] = cls_name

    # Force JSON Schema Draft 7
    raw_schema["$schema"] = "http://json-schema.org/draft-07/schema#"

    # Dereference and inline enums
    deref = jsonref.replace_refs(raw_schema, merge_props=False, proxies=False)
    defs = deref.pop("$defs", {})

    def inline_enums(obj):
        if isinstance(obj, dict):
            if "$ref" in obj:
                ref = obj.pop("$ref")
                enum_name = ref.rsplit("/", 1)[-1]
                enum_def = defs.get(enum_name, {})
                if "enum" in enum_def:
                    obj["enum"] = enum_def["enum"]
                    if "title" in enum_def:
                        obj["title"] = enum_def["title"]
                return
            for value in obj.values():
                inline_enums(value)
        elif isinstance(obj, list):
            for item in obj:
                inline_enums(item)

    inline_enums(deref.get("properties", {}))

    # Combine anyOf enums into single enum for efficiency
    def combine_anyof_enums(obj):
        if isinstance(obj, dict):
            # Check if this is an anyOf with multiple enum options
            if "anyOf" in obj and isinstance(obj["anyOf"], list):
                # Check if all items in anyOf are enums
                all_enums = all(
                    isinstance(item, dict) and "enum" in item
                    for item in obj["anyOf"]
                )

                if all_enums:
                    # Save anyOf items before deleting
                    anyof_items = obj["anyOf"]

                    # Combine all enum values into a single list
                    combined_enums = []
                    for item in anyof_items:
                        combined_enums.extend(item["enum"])

                    # Replace anyOf with single enum
                    obj["enum"] = combined_enums
                    del obj["anyOf"]

                    # Keep the description if not already present
                    if "description" not in obj and any("description" in item for item in anyof_items):
                        # Use first non-empty description
                        for item in anyof_items:
                            if "description" in item and item["description"]:
                                obj["description"] = item["description"]
                                break

            # Recurse into nested objects
            for value in obj.values():
                combine_anyof_enums(value)
        elif isinstance(obj, list):
            for item in obj:
                combine_anyof_enums(item)

    combine_anyof_enums(deref.get("properties", {}))

    # Remove spurious `required` entries from if-then blocks.
    # LinkML adds a field to then.required whenever a postcondition constrains it,
    # even when the intent is only to add maximum/minimum — not to make it required.
    # Heuristic: if then.properties[field] is non-empty (has a real constraint like
    # maximum), the required entry is spurious and should be removed. If it is empty
    # ({}), the required IS the constraint (e.g. ageUnit required when age present)
    # and must be kept.
    for block in [deref] + deref.get("allOf", []):
        then = block.get("then", {})
        if "required" not in then:
            continue
        then_props = then.get("properties", {})
        then["required"] = [
            f for f in then["required"]
            if not then_props.get(f)  # keep if property constraint is absent or empty
        ]
        if not then["required"]:
            del then["required"]

    # Remove spurious top-level `type` on properties with heterogeneous anyOf.
    # LinkML emits `type: string` alongside `anyOf` even when anyOf includes
    # numeric branches, making numbers fail validation. Strip it when anyOf
    # already covers the type constraints.
    if "properties" in deref:
        for prop_schema in deref["properties"].values():
            if isinstance(prop_schema, dict) and "anyOf" in prop_schema and "type" in prop_schema:
                anyof_types = {item.get("type") for item in prop_schema["anyOf"] if isinstance(item, dict)}
                if len(anyof_types) > 1 or anyof_types - {prop_schema["type"]}:
                    del prop_schema["type"]

    # Set title to match property key name
    if "properties" in deref:
        for prop_name, prop_schema in deref["properties"].items():
            if isinstance(prop_schema, dict):
                prop_schema["title"] = prop_name

    # Remove unwanted metadata
    for key in ["additionalProperties", "metamodel_version", "version"]:
        deref.pop(key, None)

    # Remove Filename and Component properties (issue #708)
    if "properties" in deref:
        for field in ["Filename", "Component"]:
            deref["properties"].pop(field, None)

    # Also remove from required array if present
    if "required" in deref:
        deref["required"] = [r for r in deref["required"] if r not in ["Filename", "Component"]]

    # Emit annotations.maxLength as JSON Schema maxLength
    if schema_yaml_path and "properties" in deref:
        apply_max_lengths(deref["properties"], get_class_max_lengths(schema_yaml_path, cls_name))

    # Reorder properties to match YAML order
    if schema_yaml_path and "properties" in deref:
        property_order = get_class_property_order(schema_yaml_path, cls_name)
        deref["properties"] = reorder_properties(deref["properties"], property_order)

    if is_file_based_template(schema_yaml_path, cls_name):
        exempt_folders(deref)

    return deref

def validate_schemas(paths: list[Path], syn: synapseclient.Synapse) -> dict[Path, bool]:
    """Validate schemas against Synapse API (dry run) in parallel.

    Starts all async jobs concurrently, then polls until every job settles.
    Returns a mapping of path → passed (bool).
    """
    # --- start all jobs ---
    pending: dict[str, Path] = {}  # token → path
    results: dict[Path, bool] = {}

    def _start(path: Path):
        data = json.loads(path.read_text())
        body = json.dumps({"schema": data, "dryRun": True})
        resp = syn.restPOST("/schema/type/create/async/start", body)
        return resp["token"], path

    print(f"\n🚀 Starting {len(paths)} Synapse validation jobs...")
    with ThreadPoolExecutor(max_workers=10) as pool:
        futures = {pool.submit(_start, p): p for p in paths}
        for future in as_completed(futures):
            path = futures[future]
            try:
                token, p = future.result()
                pending[token] = p
            except Exception as e:
                print(f"❌ Could not start job for {path.name}: {e}")
                results[path] = False

    # --- poll until all jobs settle ---
    print(f"⏳ Polling {len(pending)} jobs...")
    while pending:
        settled_tokens = []
        for token, path in list(pending.items()):
            try:
                status = syn.restGET(f"/asynchronous/job/{token}")
                if status["jobState"] == "PROCESSING":
                    continue
                settled_tokens.append(token)
                if status["jobState"] == "FAILED":
                    print(f"❌ {path.name} FAILED: {status.get('errorMessage')}")
                    results[path] = False
                else:
                    print(f"✅ {path.name} OK")
                    results[path] = True
            except Exception as e:
                print(f"❌ Exception polling {path.name}: {e}")
                results[path] = False
                settled_tokens.append(token)
        for t in settled_tokens:
            del pending[t]
        if pending:
            time.sleep(2)

    return results

def main():
    parser = argparse.ArgumentParser(description="Generate and validate JSON schemas from LinkML")
    parser.add_argument("--schema-yaml",
                       default="dist/NF.yaml",
                       help="Path to LinkML YAML schema file (default: dist/NF.yaml)")
    parser.add_argument("--output-dir",
                       default="registered-json-schemas",
                       help="Output directory for JSON schemas (default: registered-json-schemas)")
    parser.add_argument("--log-file",
                       default="schema-validation-log.md",
                       help="Path to validation log file (default: schema-validation-log.md)")
    parser.add_argument("--version",
                       default=None,
                       help="Semantic version to include in schema URIs (e.g., 9.9.0)")
    parser.add_argument("--skip-validation",
                       action="store_true",
                       help="Skip validation step and only generate JSON schemas")
    parser.add_argument("--class",
                       dest="class_name",
                       default=None,
                       help="Generate schema for a specific class only (e.g., DataLandscape)")
    parser.add_argument("--validate-changed-only",
                       action="store_true",
                       help=("Validate only schemas whose generated content differs from what "
                             "was already on disk. Intended for PR CI, where the committed "
                             "artifacts from main are the baseline. Full rebuilds on main "
                             "should NOT use this."))

    args = parser.parse_args()
    
    # Set up paths
    SCHEMA_YAML = Path(args.schema_yaml)
    OUT_DIR = Path(args.output_dir)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    
    if not SCHEMA_YAML.exists():
        print(f"❌ Schema file not found: {SCHEMA_YAML}")
        exit(1)
    
    # Get class names
    master = yaml.safe_load(SCHEMA_YAML.read_text())
    classes = master.get("classes", {})

    # Mixins are reusable slot bundles, not templates -- their slots and rules are
    # already materialized into the classes that use them.  Generating schemas for
    # them would publish (and eventually register in Synapse) meaningless types.
    mixins = {name for name, cls in classes.items() if cls and cls.get("mixin")}
    if mixins:
        classes = {k: v for k, v in classes.items() if k not in mixins}
        print(f"⏭️  Skipping {len(mixins)} mixin class(es): {', '.join(sorted(mixins))}")

    # Filter to specific class if requested
    if args.class_name:
        if args.class_name not in classes:
            print(f"❌ Class '{args.class_name}' not found in schema")
            print(f"Available classes: {', '.join(sorted(classes.keys()))}")
            exit(1)
        classes = {args.class_name: classes[args.class_name]}
        print(f"🔨 Generating JSON schema for class: {args.class_name}")
    else:
        print(f"🔨 Generating JSON schemas for {len(classes)} classes...")

    # Processes, not threads: generation is CPU-bound pure Python, so a thread pool is
    # serialized by the GIL.  Measured on the 63-class model, thread-based in-process
    # generation ran 2x slower than the subprocess-per-class approach it replaced;
    # processes keep the parallelism while still amortizing the schema parse, which each
    # worker does once in its initializer instead of once per class.
    workers = min(8, os.cpu_count() or 1, len(classes))
    print(f"🔨 Generating {len(classes)} schemas across {workers} worker process(es)...")
    generated, changed = [], []
    with ProcessPoolExecutor(
        max_workers=workers,
        initializer=_worker_init,
        initargs=(SCHEMA_YAML,),
    ) as pool:
        futures = {
            pool.submit(_worker_generate, name, SCHEMA_YAML, args.version, OUT_DIR): name
            for name in classes
        }
        for future in as_completed(futures):
            cls_name, ok, was_changed = future.result()
            if ok:
                generated.append(cls_name)
                if was_changed:
                    changed.append(cls_name)
            print(f"  {'✅' if ok else '❌'}{' *' if was_changed else '  '} {cls_name}")

    generated_count = len(generated)
    failed_to_generate = sorted(set(classes) - set(generated))
    changed.sort()
    print(f"✅ Generated {generated_count} JSON schema{'s' if generated_count != 1 else ''}"
          f" ({len(changed)} changed)")

    # Bail before validation. A class that failed to generate cannot show up as changed,
    # so it would otherwise sail through --validate-changed-only and report success.
    if failed_to_generate:
        print(f"\n❌ {len(failed_to_generate)} class(es) failed to generate: "
              f"{', '.join(failed_to_generate)}")
        Path(args.log_file).write_text(
            "# Schema Validation Report\n\n"
            f"❌ {len(failed_to_generate)} class(es) failed to generate, so nothing was "
            "validated\n\n"
            + "".join(f"- `{name}`\n" for name in failed_to_generate)
        )
        exit(1)

    if args.skip_validation:
        print("\n⏭️  Skipping validation (--skip-validation flag set)")
        return

    # Only validate the schemas we generated in this run
    if args.validate_changed_only:
        schemas_to_validate = [OUT_DIR / f"{name}.json" for name in changed]
        skipped = generated_count - len(schemas_to_validate)
        print(f"\n🎯 Validating only changed schemas: {len(schemas_to_validate)} of "
              f"{generated_count} ({skipped} unchanged, skipped)")
        if not schemas_to_validate:
            print("✅ No schema content changed; nothing to validate.")
    elif args.class_name:
        schemas_to_validate = [OUT_DIR / f"{args.class_name}.json"]
    else:
        schemas_to_validate = sorted(OUT_DIR.glob('*.json'))

    if schemas_to_validate:
        # Initialize Synapse client once for all validations
        syn = synapseclient.Synapse()
        auth_token = os.environ.get('SYNAPSE_AUTH_TOKEN')
        if not auth_token:
            print("❌ SYNAPSE_AUTH_TOKEN environment variable is required for validation")
            exit(1)
        syn.login(authToken=auth_token)
        results_map = validate_schemas(schemas_to_validate, syn)
    else:
        results_map = {}

    # Summary
    passed = sum(results_map.values())
    failed = len(results_map) - passed

    print(f"\n🎉 Validation complete: {passed} passed, {failed} failed")

    # Log validation results to markdown file.  The list is the schemas that were
    # actually submitted -- under --validate-changed-only that is the handful whose
    # content moved, not a wall of green ticks for every schema in the directory.
    scope = "changed " if args.validate_changed_only else ""
    if failed:
        headline = f"❌ {failed} of {len(schemas_to_validate)} {scope}schema(s) failed validation"
    elif not schemas_to_validate:
        headline = "✅ No schema content changed"
    else:
        headline = f"✅ {passed} {scope}schema(s) validated against Synapse"

    log_content = f"""# Schema Validation Report

{headline}

- **Schemas generated:** {generated_count}
- **Changed:** {len(changed)}
- **Validated:** {len(schemas_to_validate)}

_Generated {time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())}_
"""

    if schemas_to_validate:
        log_content += "\n## Details\n"
        for json_file in schemas_to_validate:
            result = results_map.get(json_file, False)
            status = "✅ PASSED" if result else "❌ FAILED"
            log_content += f"- `{json_file.stem}`: {status}\n"

    # Write log file
    log_file = Path(args.log_file)
    log_file.write_text(log_content)
    print(f"\n📝 Validation report written to {log_file}")

    # Exit with error code if any validations failed
    if failed > 0:
        print(f"\n❌ {failed} schema(s) failed validation. Please fix and try again.")
        exit(1)
    else:
        print(f"\n✅ All {passed} schemas passed validation!")

if __name__ == "__main__":
    main()
