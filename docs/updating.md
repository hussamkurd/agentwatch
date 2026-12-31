# Updates, rollback and publishing

Use `agentwatch --version` and `command -v agentwatch` to identify the runtime and launch path. Older builds may lack the version flag. AgentWatch 2.5.0 recommends Rust. The existing `sh update.sh` command updates **only the Python fallback**.

## Update the native build

Quit the list with **q**. Keep your current executable until the new one builds and passes the [native checks](rust.md#verify-the-native-build). From a clean checkout, run the following.

```sh
git switch main
git pull --ff-only
cargo build --release --locked --manifest-path rust/Cargo.toml --target-dir rust/target
./rust/target/release/agentwatch --version
```

If you run from the checkout, launch the rebuilt file. For a standalone installation, set `target` to the existing executable. If you use a symlink or wrapper, use the actual binary it launches so you keep your wrapper and settings intact.

```sh
(
    set -e
    target="$HOME/.local/bin/agentwatch"
    test -f "$target" && test ! -L "$target" || exit 1
    cp -p "$target" "$target.previous"
    install -m 755 rust/target/release/agentwatch "$target.new"
    cmp rust/target/release/agentwatch "$target.new"
    mv -f "$target.new" "$target"
    "$target" --version
)
```

To roll back, quit the dashboard, copy the saved `.previous` file over the same target, then check `agentwatch --version`. You can also run the [Python fallback](rust.md#python-fallback) directly. Pins, aliases and archived rows persist across versions.

## Update the Python fallback

Use the [quick start prerequisites](../README.md#quick-start) and a trusted Git remote. The updater runs the build and tests from that remote. Check `git remote -v` and save any pending work before starting.

```sh
git switch main
sh update.sh
```

The updater requires a clean checkout. It stops if local commits would be lost. It builds a temporary copy of the fetched commit and runs the [verification suites](guide.md#verify), including the 400-row test. This can take several minutes.

Before installation it checks that local HEAD and the remote main branch still match the tested commit. It also compares every local Python source file with the archive. A failed test leaves the installed executable in place, even if the checkout has advanced. Fix the reported problem and rerun the updater.

After a successful replacement, the updater compares the installed file with the tested build and checks that it starts. Look for `Verified` followed by the commit ID. Restart the dashboard. If you normally launch it from your PATH, check `command -v agentwatch`. A separate copy outside this checkout will need to be updated separately.

## Verify or roll back the Python archive

Run `git fetch origin` and then `git rev-parse HEAD origin/main`. The two IDs should match, and `git status --porcelain` should print nothing. To verify the executable without replacing it, rebuild the committed sources in a temporary directory.

```sh
(
    set -e
    tmp=$(mktemp -d)
    trap 'rm -rf "$tmp"' EXIT
    git archive HEAD > "$tmp/source.tar"
    tar -xf "$tmp/source.tar" -C "$tmp"
    python3 "$tmp/build.py"
    cmp "$tmp/dist/agentwatch" dist/agentwatch
)
```

A successful comparison prints nothing. When the executable changes, the updater saves the prior version as `dist/agentwatch.previous`. To restore it, run `cp -p dist/agentwatch.previous dist/restore && mv -f dist/restore dist/agentwatch` and restart. This leaves the source checkout unchanged.

## Publish a change

1. Create a feature branch from an updated main checkout. Change the native source under `rust/src/` or the fallback under `src/`, add tests and update the relevant documentation.
2. Stage only intended files. Review `git diff --cached` and `git status --short`. Keep credentials, personal paths, private URLs, session data and local launchers out of commits. Use environment variables for machine settings. Check screenshots for private information.
3. Commit and run the [verification suites](guide.md#verify) in a fresh checkout of the commit. A separate worktree keeps the test build from overwriting your installed executable.
4. When the review and tests pass, push the feature branch and open a pull request against main. After merging, switch back to main and follow the update steps for your runtime. Publishing source changes does not update existing installations.
