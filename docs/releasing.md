# Releasing

This page is for maintainers. It covers the docs site and publishing to PyPI.

## Cutting a release

1. Update `version` in `pyproject.toml` **and** `src/plcwright/__init__.py` (`tests` fail if they disagree).
2. Move the `Unreleased` notes in `CHANGELOG.md` under the new version heading.
3. Merge to `main` once CI is green.
4. Tag and create the GitHub release:

    ```bash
    git tag -a vX.Y.Z -m "PLCwright vX.Y.Z"
    git push origin vX.Y.Z
    gh release create vX.Y.Z --generate-notes
    ```

5. Publishing the GitHub release triggers `.github/workflows/release.yml`, which builds, checks the artefacts, installs
   the wheel in a clean environment, and uploads to PyPI.

## Publishing to PyPI (one-time owner setup)

The release workflow uses **trusted publishing** ([OIDC](https://docs.pypi.org/trusted-publishers/)): no API token is
stored in GitHub. PyPI trusts a specific repository + workflow + environment instead. Nothing is created
automatically; you must do these steps once:

1. **Create accounts** on [pypi.org](https://pypi.org/account/register/) and, for dry runs,
   [test.pypi.org](https://test.pypi.org/account/register/). Enable two-factor authentication on both.
2. **Check the name** `plcwright` is still free: <https://pypi.org/project/plcwright/> should show 404. If it is
   taken, choose another name in `pyproject.toml` (`[project] name`) before continuing.
3. **Add a pending publisher** (this lets the very first upload create the project). On PyPI go to
   *Your account → Publishing → Add a new pending publisher* and enter:

    | Field | Value |
    | --- | --- |
    | PyPI project name | `plcwright` |
    | Owner | `thehardikverma` |
    | Repository name | `plcwright` |
    | Workflow name | `release.yml` |
    | Environment name | `pypi` |

    Repeat on TestPyPI with environment name `testpypi`.
4. **Create the GitHub environments** at *Settings → Environments*: `pypi` (add yourself under *Required reviewers*
   so every release needs a click) and `testpypi`.
5. **Dry run to TestPyPI**: *Actions → Release → Run workflow* (leave "target" as `testpypi`). Then verify:

    ```bash
    python -m venv /tmp/t && /tmp/t/bin/pip install --index-url https://test.pypi.org/simple/ plcwright
    /tmp/t/bin/plcwright doctor
    ```

6. **Real release**: publish a GitHub release (step 4 above). Approve the `pypi` environment deployment when GitHub asks.

!!! info "Why trusted publishing"
    Tokens can leak and never expire by themselves. With OIDC each upload gets a short-lived credential bound to this
    workflow, and PyPI attaches [attestations](https://docs.pypi.org/attestations/) that prove where the files were
    built.

## Docs site

The documentation is built with [MkDocs Material](https://squidfunk.github.io/mkdocs-material/) from `docs/` and
`mkdocs.yml`. `.github/workflows/docs.yml` builds it with `--strict` on every pull request and deploys it to GitHub
Pages from `main`.

```bash
pip install -e ".[docs]"
mkdocs serve            # live preview on http://127.0.0.1:8000
mkdocs build --strict   # what CI runs; fails on broken links
```

Pages are enabled with *Settings → Pages → Source: GitHub Actions*. The site lives at
<https://thehardikverma.github.io/plcwright/>.
