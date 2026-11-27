# V3 working conventions

This is the V3 product workspace. Use the sibling `Aviation Agentic Digital Twin` project for explicitly requested architecture, role and connection reference. Do not import its case narratives, datasets, private run artifacts, answer keys or secrets as implementation fixtures.

## User-selected architecture

- Two coordinators: Fable and Astra. Preserve both routing decisions.
- Select relevant specialists from the nine-role roster; always include the general agent.
- Specialist instructions describe the perspective simply. Shared evidence handling must distinguish observations, hypotheses and missing information.
- Astra performs synthesis, Bayesian encoding, and Bayesian decoding.
- Jev evaluates every candidate; retain all estimates and forward every candidate in ranked order. Ranking is not verification. Hypotheses must not be encoded as observed evidence.
- The Bayesian calculation must use an explicit validated schema and probability tables. Never silently apply invented fixture parameters to live inputs or count the same observation twice.
- Show the actual execution flow and English answers before and after Bayesian inference.
- Demo actor responses/scores and model parameters are invented and must remain labeled. Never silently fall back from live errors to demo outputs.

## Development

Run `python3 -m unittest discover -s tests -v` for offline checks. Live provider calls are separate from offline verification and may cost money. Credentials stay in the existing Keychain; never print, copy or commit them. User-entered narratives and run artifacts belong in ignored `runtime/`.
