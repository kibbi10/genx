# Git reference for this GenX fork

Run these commands from the repository directory.

## Branches and remotes

```bash
git status
git branch -a
git remote -v
```

- `HEAD` is the currently checked-out commit, usually the tip of your current branch.
- `origin` is your fork: `https://github.com/kibbi10/genx.git`.
- `upstream` is the original repository: `https://github.com/aglavic/genx.git`.
- The original repository uses `master`. Substitute `main` below if that is the local branch you want to compare against.

## Find changed files

Compare the current contents of `master` and your current commit:

```bash
git diff --name-status master HEAD
git diff --stat master HEAD
```

Status letters include `M` (modified), `A` (added), and `D` (deleted).

Inspect all application source changes, or just one file:

```bash
git diff master HEAD -- genx/genx/
git diff master HEAD -- genx/genx/gui/main_window.py
```

To compare against the latest original repository, fetch first:

```bash
git fetch upstream
git diff --name-status upstream/master HEAD
git diff upstream/master HEAD -- genx/genx/gui/main_window.py
```

Fetching updates remote references without changing your working files.

### Direct comparison versus changes since branching

- `git diff master HEAD` compares the two commits' file contents directly.
- `git diff master...HEAD` compares the common ancestor with `HEAD`, showing changes on your branch since that ancestor.

After merges, the three-dot form can warn about multiple merge bases. Use the direct comparison when you want to see how the files differ now.

These comparisons use committed contents. To see uncommitted changes, use `git diff` (unstaged), `git diff --cached` (staged), or `git diff HEAD` (both).

## Side-by-side comparison in MacVim

Configure the command once:

```bash
git config --global difftool.mvimdiff.cmd 'mvim -f -d "$LOCAL" "$REMOTE"'
```

Compare one file:

```bash
git difftool --no-prompt --tool=mvimdiff master HEAD -- genx/genx/gui/main_window.py
```

Compare all changed files, opening them one at a time:

```bash
git difftool --no-prompt --tool=mvimdiff master HEAD
```

Compare against the original repository:

```bash
git fetch upstream
git difftool --no-prompt --tool=mvimdiff upstream/master HEAD
```

`-d` enables diff mode. `-f` keeps MacVim in the foreground so Git waits until you close it. `--no-prompt` skips Git's launch confirmation for each file.

The `mvim` command must be available in your terminal. If necessary, replace it in the configuration with the full path to the MacVim executable.

## Side-by-side comparison in VS Code

Configure the command once:

```bash
git config --global difftool.vscode.cmd 'code --wait --diff "$LOCAL" "$REMOTE"'
```

Compare one file or all changed files:

```bash
git difftool --no-prompt --tool=vscode master HEAD -- genx/genx/gui/main_window.py
git difftool --no-prompt --tool=vscode master HEAD
```

The `code` command must be available in your terminal. If the editor shows an inline diff, use its diff editor menu to switch to side-by-side view.

Optionally make VS Code the default diff tool, allowing you to omit `--tool=vscode`:

```bash
git config --global diff.tool vscode
```

The `--global` settings apply to all your repositories. Omit `--global` to configure only this repository. Branch comparisons do not require switching branches or modifying working files; use the diff views for inspection.

## Update your current branch from the original repository

First check your current branch and commit or stash any uncommitted changes:

```bash
git status
```

Fetch and merge the latest upstream branch:

```bash
git fetch upstream
git merge upstream/master
```

This updates whichever branch you currently have checked out and preserves its commits. If there are conflicts, Git pauses for you to resolve them. You can cancel an in-progress merge with:

```bash
git merge --abort
```

After a successful merge, push the current branch to your fork:

```bash
git push origin HEAD
```

### Update to a specific release instead

Fetch upstream tags and find the exact release tag:

```bash
git fetch upstream --tags
git tag --list '*3.8.11*'
```

Merge the exact tag printed by that command. For example, only if the tag is named `v3.8.11`:

```bash
git merge v3.8.11
git push origin HEAD
```

Choose either the release tag or the latest `upstream/master`, depending on the version you want.
