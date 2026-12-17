# DIY Research Flow · Agent entry

Start in the repository root. Read [the handoff guide](docs/agent.md) for the input fields, API settings and expected outputs. Use `./ra` for v2 studies. [README.md](README.md) covers the original CLI and v1 text studies.

1. On a fresh checkout run `./ra setup` with Python 3.11–3.13 on macOS or Linux. With an existing environment, use `./ra check`. Run `./ra demo` for a local self-check. Expect `calibrated` and `verified: true`.
2. With only a domain, turn it into an English search phrase and use `./ra survey "handwritten digit recognition"` with the actual phrase. Review sources, record inclusions and exclusions, check licenses and reproducibility, then prepare a v2 pack. If no runnable pack can be built from the available material, return the candidate list and specific gaps. Never substitute demo scores for results in the requested domain.
3. With a v2 pack, write a request such as `{"task":"study","pack":"examples/optical/pack.json","engine":"local","mode":"semi"}`. Use `./ra check REQUEST.json` then `./ra run REQUEST.json`. All relative paths start at the checkout root. Each run gets a new directory under `runs/`. The ready-to-run [local example](examples/agent/local.json) selects automatic mode.
4. For an existing study, read `./ra status STUDY` and `./ra verify STUDY` before `./ra resume STUDY`. Do not restart a completed study. At `waiting`, show the researcher the pending gate and proposal. Never approve a manual gate on their behalf. Inspect a pause before retrying. Use the existing approved budget.
5. Parse stdout as one JSON object. Progress goes to stderr. Return the status, study directory, pending gate or pilot verdict, paired effects, missing measurements, limitations and evidence paths. `verified` describes record consistency. Only `complete` indicates a full measured study. Retain negative results.

No keys are required for local studies or arXiv metadata. Only explicitly selected Claude runs may incur model charges. Keep the CodeRelay key outside the repository and out of requests, prompts and logs. The underlying `flow doctor` sends a real request.

Keep one immutable pack per study. Propose on dev, select on validation, challenge a frozen question on pilot and evaluate the frozen plan on test. Keep held-out material out of proposals. No cross-study policy updates. For development use the project virtual environment and run `.venv/bin/python -m unittest -v`.
