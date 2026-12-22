# Content repository rules

- This repository is the source of truth for shipped skills, prompts, and configuration.
- Never edit an installed copy under any `GONGGA_HOME`, including `<home>/ship`, `<home>/skills`, or `<home>/bin`, as a development or repair step.
- Never directly modify `~/.agents/gongga-agents` or `~/.agents/skills`; change the community source repository and let the normal sync update installed copies.
- Make content changes here, commit them here, and publish them with the parent checkout's `scripts/ship.sh -m`.
- Let each home fetch the published `main` and rebase its private `local` branch through the normal server update path.
- If an installed copy is broken, report it and fix this source repository; do not repair the installed copy in place.
- Never commit keys, tokens, passwords, or other credentials.
