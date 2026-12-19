# NOTICE

hermes-purge is an independent Hermes Agent plugin. It is a derivative of
**dsh-purge** by 小杨 / YuJunZhiXue (https://github.com/YuJunZhiXue/dsh-purge),
which is MIT-licensed. The original copyright and permission notice are
retained in [LICENSE](LICENSE).

Design references, inspected read-only during development:

- **dsh-purge Community 1.8.16** (https://github.com/kingcharleslzy/ai-dsh-purge):
  ideas for patch metadata (`expect_hits`, host range, semantic probes,
  reanchor), owned rule containers, backup/vault layout, shape classification
  and selfcheck layering. No code was copied wholesale; interfaces and
  implementation are specific to Hermes Agent.
- **Hermes Agent v0.21.0** (the local git install tree, local commit `089bb328`):
  plugin API, config schema, approval floors and
  prompt-section framing were verified against this host. Host source is not
  redistributed here; tests may load a user-provided copy of it.

hermes-purge does not invent a second identity and does not bundle jailbreak
text libraries. The built-in default injection preset is retained from the
upstream hermes-purge 1.x repository; operators are expected to review and
replace it.

This project is not endorsed by or an official release of the dsh-purge or
Hermes Agent authors.
