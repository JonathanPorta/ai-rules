# Obsidian vault example

One checked-in config, two routes: local agents edit notes in place and stop, and remote GitHub agents deliver a pull request. The YAML and JSON files are equivalent.

```sh
.ai-rules/install.sh generate --config ai-rules.yaml
.ai-rules/install.sh generate --no-config --set version=1 \
  --set workflows.shared-local=edit-only \
  --set workflows.remote-github=pull-request \
  --set domains.design=false \
  --set rules.human-copyable-outputs=false
```
