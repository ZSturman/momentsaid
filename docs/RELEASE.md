# Release checklist

The repository is public. Publishing a release, or uploading to PyPI, needs the owner's decision.

## Check

```sh
uv run python -m unittest discover -s tests
python3 ops/hooks/check.py --history public
uv run python ops/privacy_scan.py src tests docs README.md CHANGELOG.md     # read the output
uv export --all-extras --no-dev --no-emit-project --format requirements-txt > /tmp/req.txt && uvx pip-audit -r /tmp/req.txt --disable-pip
rm -rf dist && uv build && python3 ops/hooks/check.py --package dist/*
```

Then install the wheel with `uv tool install` in an empty home folder (`env -i HOME=…`), make the demo archive (`momentsaid make-demo`), and import, transcribe, search, measure and export it. Repeat with the network blocked, and check that the block works. Screenshots in `docs/images/` may show only the demo archive.

## Update the GitHub repository

Development happens on the local `main`, whose old history is private and must never be pushed. The local `public` branch is what GitHub shows as `main`. Add the current state to it as one new commit:

```sh
git config user.email                  # must end in @users.noreply.github.com
git update-ref refs/heads/public "$(git commit-tree 'main^{tree}' -p public -m 'What changed')"
MOMENTSAID_ALLOW_PUSH=1 git push origin public:main
```

The Checks workflow then runs the private-content check, the tests and the package build. Standard Linux and Mac runners are free for public repositories; runners with `-large` or `-xlarge` in their name are not.

## Publish a release

1. Put the release date in `CHANGELOG.md`, and for 0.2.0 remove the "not released yet" note from the README. Update the `public` branch.
2. Run the **Checks** and **Fresh Mac** workflows and wait for both. Fresh Mac installs the app and transcribes the demo on Macs that have never seen it.
3. Build the packages from a clean clone of `public`, check them and replace the ones in the draft.
4. Publish the draft. This creates the tag and makes the download link in the README work.
5. Follow the README once from the public page, on another Mac if possible.
6. PyPI, if ever wanted: remove the `Private :: Do Not Upload` classifier, build again and upload.

## What guards against publishing by accident

| Guard | Stops |
|---|---|
| `.gitignore` | Media, transcripts, databases, keys, `private/`, `Added/`, `participants.json` |
| `exclude` in `pyproject.toml` | The same files entering a package. The folder lists there override `.gitignore` |
| `ops/hooks/pre-commit` | Those files even when added with `-f`, pictures outside `docs/images/`, home-folder paths, email addresses, credentials and participants' names, in upper or lower case |
| `ops/hooks/pre-push` | Every push, unless `MOMENTSAID_ALLOW_PUSH=1` is set. Even then, any history with a personal email address or with something the commit check refuses |
| `Private :: Do Not Upload` | PyPI uploads |

The hooks need one command per clone: `git config core.hooksPath ops/hooks`. `--no-verify` skips them.
