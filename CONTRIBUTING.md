# Contributing to Dropkeep

Dropkeep is a single-user, self-hosted application. Contributions should preserve
existing watches and price history, work without optional LLM/browser services,
and avoid adding infrastructure dependencies for ordinary HTTP stores.

## Development

Install Python 3.12+, uv, and Node.js 22+, then run `./scripts/setup.sh` from a clone.
Run the backend with `cd backend && uv run dropkeep serve`; for frontend hot reload,
run `cd frontend && npm run dev`. Enter your local API token or pairing code in the UI.

```bash
cd backend
uv run ruff check .
uv run ruff format --check .
uv run pytest
cd ../frontend
npm run lint
npm run format:check
npm run build
npm run test:unit
npx playwright install --with-deps chromium
npm run test:e2e
npm run test:e2e:integration
```

Container verification from the repository root:

```bash
docker build -t dropkeep:review .
python3 scripts/smoke_container.py dropkeep:review
```

The smoke test creates and removes only its own randomly named container and volume.
It checks an empty installation, pairing, unprivileged application execution, pack
import/export, and persistence across restart.

## Changes and source packs

- Prefer the [source-pack format](docs/SOURCE_PACKS.md) for HTML/JSON merchants.
- Add a Python adapter only when declarative rules do not cover the site's protocol.
- Add a regression test for changed behavior; use fixtures instead of live stores in CI.
- Include an Alembic migration for schema changes and test upgrading an old database.
- Keep secrets, runtime data, browser sessions, and private configuration out of commits.
- Describe the user-visible change, compatibility considerations, and checks in the PR.

## Releases

Versions are automatic. Give each pull request a title such as `feat: add CSV import` or
`fix: keep the selected city`, and squash-merge it. Before 1.0, `fix:` raises the patch
version, and `feat:` or a breaking change (`feat!:`) raises the minor version. A release pull request collects these changes; merging it tags the version,
writes the changelog, creates the GitHub release and publishes the Docker image.

## Code size

Keep new functions under 50 lines and below cyclomatic complexity 10. The limits in
`backend/pyproject.toml` (`max-complexity` and the 50-statement rule) are ceilings for
existing code, not targets: they only go down. A few older functions are marked
`# noqa: PLR0915 - legacy`; when you change one, split it rather than extending it.

## License and sign-off

Dropkeep is licensed under the [AGPL-3.0](LICENSE). Contributions are accepted under that license.

Sign off every commit to certify the [Developer Certificate of Origin](https://developercertificate.org/): that you wrote the change, or otherwise have the right to submit it under the project's license. Add the sign-off with `git commit -s`, which appends:

```
Signed-off-by: Your Name <you@example.com>
```

Use your real name or a consistent public handle and an email you can be reached at. Pull requests with unsigned commits are asked to add the sign-off (`git rebase --signoff main`) before merging.

Source packs and store rules are separate from the application code: each pack declares its own license, MIT by default.
