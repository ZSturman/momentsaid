# Release checklist

The repository is private. Making it public, or uploading to PyPI, needs the owner's decision.

## Check

```sh
uv run python -m unittest discover -s tests
python3 ops/hooks/check.py --history public
uv run python ops/privacy_scan.py src tests docs README.md CHANGELOG.md     # read the output
uv export --all-extras --no-dev --no-emit-project --format requirements-txt > /tmp/req.txt && uvx pip-audit -r /tmp/req.txt --disable-pip
rm -rf dist && uv build && python3 ops/hooks/check.py --package dist/*
```

Then install the wheel with `uv tool install` in an empty home folder (`env -i HOME=…`), make the demo archive (`conversation-archive make-demo`), and import, transcribe, search, measure and export it. Repeat with the network blocked, and check that the block works. Screenshots in `docs/images/` may show only the demo archive.

## Update the GitHub repository

Development happens on the local `main`, whose old history is private and must never be pushed. The local `public` branch is what GitHub shows as `main`. Add the current state to it as one new commit:

```sh
git config user.email                  # must end in @users.noreply.github.com
git update-ref refs/heads/public "$(git commit-tree 'main^{tree}' -p public -m 'What changed')"
CONVERSATION_ARCHIVE_ALLOW_PUSH=1 git push origin public:main
```

The Checks workflow then runs the private-content check, the tests and the package build. Mac tests start once the repository is public, because Mac runners are free only there.

The free minutes for private repositories are shared by all of an account's repositories. To push without using any, run the same checks locally and turn the workflow off for the push: `gh workflow disable checks.yml`, then `gh workflow enable checks.yml`.

## Make it public

1. Decide the name. To change it, rename the package, commands, repository and links before anything is published.
2. Read the repository and the draft release on GitHub as a stranger would.
3. Put the release date in `CHANGELOG.md`, build the packages again, check them and replace the ones in the draft.
4. Settings → General → Danger Zone → Change visibility.
5. Run the **Checks** and **Fresh Mac** workflows. Both use Mac runners, which are free for public repositories. Fresh Mac installs the app and transcribes the demo on a Mac that has never seen it. It has not run before, so expect to fix the workflow itself.
6. Turn on secret scanning with push protection and private vulnerability reporting (Settings → Advanced Security).
7. Publish the draft release. This creates the tag and makes the download link in the README work.
8. Follow the README once from the public page, on another Mac if possible.
9. PyPI, if ever wanted: remove the `Private :: Do Not Upload` classifier, build again and upload.

## What guards against publishing by accident

| Guard | Stops |
|---|---|
| `.gitignore` | Media, transcripts, databases, keys, `private/`, `Added/`, `participants.json` |
| `exclude` in `pyproject.toml` | The same files entering a package. The folder lists there override `.gitignore` |
| `ops/hooks/pre-commit` | Those files even when added with `-f`, pictures outside `docs/images/`, home-folder paths, email addresses, credentials and participants' names, in upper or lower case |
| `ops/hooks/pre-push` | Every push, unless `CONVERSATION_ARCHIVE_ALLOW_PUSH=1` is set. Even then, any history with a personal email address or with something the commit check refuses |
| `Private :: Do Not Upload` | PyPI uploads |

The hooks need one command per clone: `git config core.hooksPath ops/hooks`. `--no-verify` skips them.
