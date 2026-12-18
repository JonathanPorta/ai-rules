"""Per-repository AI rules generator.

Pipeline, each step passing plain data to the next:

    catalog      load and validate generator/catalog.json
    schema       derive schemas/ai-rules.v1.schema.json from the catalog
    configio     discover and strictly parse ai-rules.yaml / .yml / .json
    resolve      defaults -> file -> interactive edits -> CLI, with provenance
    routes       route model: allowed/prohibited actions, evidence, loaded files
    render       resolved config -> complete expected file map, in memory
    plan         old manifest + current disk + desired file map -> change plan
    apply        preflight, staged atomic writes, rollback, manifest last
    docs         static settings reference built from the same data

Only the normalized config influences generated content.
"""

CONFIG_SCHEMA_VERSION = 1
GENERATED_DIR = ".ai-rules-generated"
MANIFEST_NAME = "manifest.json"
