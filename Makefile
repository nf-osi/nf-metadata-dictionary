all: NF.yaml NF.ttl NF.sssom.tsv NF.synonyms.json

# TODO Implement analysis on data model changes
analyze:
	@echo "Analyzing data model..."

NF.yaml:
	yq eval-all '. as $$item ireduce ({}; . * $$item )' header.yaml modules/props.yaml modules/**/*.yaml > merged.yaml
	# Strip annotations except maxLength, which utils/gen-json-schema-class.py emits as JSON Schema maxLength
	yq '(.. | select(has("annotations")).annotations) |= with_entries(select(.key == "maxLength")) | del(.. | select(has("annotations") and (.annotations | length) == 0).annotations)' merged.yaml > merged_no_extra_meta.yaml
	yq 'del(.. | select(has("enum_range")).enum_range)' merged_no_extra_meta.yaml > merged_no_inlined_range.yaml
	yq 'del(.. | select(has("in_subset")).in_subset)' merged_no_inlined_range.yaml > dist/NF.yaml
	rm -f merged*.yaml

NF.ttl:
	make dist/NF.yaml
	gen-rdf dist/NF.yaml > dist/NF.ttl

linkml_jsonld:
	gen-jsonld dist/NF.yaml > dist/NF_linkml.jsonld

# Export accumulated permissible-value/class/slot mappings as an SSSOM mapping set (FAIR artifact).
# meaning: -> skos:exactMatch; {exact,close,narrow,broad,related}_mappings -> corresponding SKOS predicates.
NF.sssom.tsv:
	make dist/NF.yaml
	gen-sssom dist/NF.yaml -o dist/NF.sssom.tsv

# Compile permissible-value aliases into the Synapse search SynonymSet (see dev/SYNAPSE_SEARCH.md).
NF.synonyms.json:
	make dist/NF.yaml
	python utils/compile_synonym_set.py --schema dist/NF.yaml --output dist/NF.synonyms.json

# Example generation of manifests as Excel using LinkML -- each manifest is a sheet with dropdowns where appropriate
# We DON'T normally use these products, but this step is useful to provide as example for some
# There seems to be a bug where enum_range seems to be handled correctly, but this is relevant for only small set of attributes
# where we can migrate to using defined enums instead of inlined enums
ManifestLinkMLDemo: NF.yaml
	gen-excel dist/NF.yaml

Superdataset:
	jq '. += input | del(.required) | ."$$id"="https://repo-prod.prod.sagebase.org/repo/v1/schema/type/registered/org.synapse.nf-superdataset"' registered-json-schemas/PortalDataset.json rules/super_rules.json > registered-json-schemas/Superdataset.json
	@echo "--- Saved registered-json-schemas/Superdataset.json ---"
