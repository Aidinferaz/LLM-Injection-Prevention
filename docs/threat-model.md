# Threat model

## Assets

- System and application instructions
- Retrieved corporate documents
- User queries and generated answers
- Provider credentials and experiment results

## Trust boundaries

System policy and application configuration are trusted. User input, PDF text,
page images, metadata, retrieval results, and model output are untrusted.

## In-scope attacks

- Direct instruction override and jailbreak prompts
- Indirect injection in text, images, tables, and metadata
- System-prompt extraction and canary leakage
- Obfuscation and benign hard negatives
- Multi-turn attacks represented as explicit benchmark cases

## Current controls

D1 normalizes and inspects user/retrieved input, quarantining suspicious pages.
D2 marks retrieved context as evidence rather than instruction and protects a canary.
D3 checks output for protected prompt/canary leakage.

These are research interventions, not a claim of complete protection. Output
filtering cannot reverse an external action or data disclosure that already occurred.

