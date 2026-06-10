# GitLab Registry Pull Diagnostics

Local Python web app for collecting investigation artifacts when users have problems pulling images from GitLab Container Registry.

The app uses only the Python standard library and is compatible with Python 3.9 or newer.

## Quick start

```bash
cd /Users/firstlast/D/gitlab_test
./run.sh
```

`run.sh` starts a local web server on `127.0.0.1`, opens Google Chrome, and shows the input form.

The script checks whether `mtr` is installed. If it is missing, the web app still opens, but diagnostics cannot be started until `mtr` is installed and visible in PATH.

The bottom of the page shows a live `Manual commands` block. It uses the current form values and can be copied into a terminal to run the same checks manually.

## Required mtr install

First check the user's shell:

```bash
echo "$SHELL"
```

Then use the matching macOS Homebrew commands.

For `zsh`:

```bash
brew install mtr
echo 'export PATH="/opt/homebrew/sbin:/usr/local/sbin:$PATH"' >> ~/.zshrc
source ~/.zshrc
```

For `bash`:

```bash
brew install mtr
if [ "$(uname)" = "Darwin" ]; then PROFILE="$HOME/.bash_profile"; else PROFILE="$HOME/.bashrc"; fi
echo 'export PATH="/opt/homebrew/sbin:/usr/local/sbin:$PATH"' >> "$PROFILE"
. "$PROFILE"
```

For `fish`:

```fish
brew install mtr
fish_add_path /opt/homebrew/sbin /usr/local/sbin
```

For another POSIX-like shell:

```bash
brew install mtr
echo 'export PATH="/opt/homebrew/sbin:/usr/local/sbin:$PATH"' >> ~/.profile
. ~/.profile
```

Linux examples:

```bash
sudo apt-get update && sudo apt-get install -y mtr-tiny
sudo yum install -y mtr
```

## Input fields

- `IMAGE`: full image reference, for example `registry.gitlab.com/group/project/image:tag`.
- `REGISTRY_HOST`: registry endpoint, for example `registry.gitlab.com`.
- `GitLab web host`: GitLab web endpoint, for example `gitlab.com` or a self-hosted GitLab host.
- `Tested username`: person or machine owner being tested.
- `Network profile`: `VPN`, `Office`, `Home`, or `ISP`.
- `Runtime`: `Docker`, `Podman`, or `containerd`.
- `Notes`: VPN name, office location, ISP, proxy/firewall context, known failure timestamps, or anything else needed for comparison.

Advanced settings control ping count, MTR count, curl repeat count, and image pull timeout.

## What the app collects

Each run creates a directory under:

```text
artifacts/runs/<run-id>/
```

The app also creates:

```text
artifacts/<run-id>.tar.gz
```

Attach that archive to Jira.

Collected files include:

- input and environment metadata
- selected runtime version and info
- proxy and network interface information
- routing table and route to registry host
- DNS lookup results against default, Cloudflare, and Google resolvers
- DNS consistency samples
- image pull runtime output
- ping results for registry and GitLab host
- traceroute results
- MTR results
- curl connectivity and timing results for `https://REGISTRY_HOST/v2/`
- generated `summary.md`
- generated `manifest.json`

## Expected curl behavior

`401 Unauthorized` from `https://REGISTRY_HOST/v2/` is usually expected when unauthenticated. It normally means DNS, TCP, TLS, and registry endpoint reachability are working.

Connection timeout, TLS failure, DNS failure, very slow first byte, or inconsistent timings are more relevant to this ticket.

## Comparison workflow

Run the same IMAGE and REGISTRY_HOST in these scenarios where possible:

- affected user on VPN
- affected user without VPN
- affected user on another network
- unaffected user on the same network
- unaffected user on another network

Compare:

- pull duration and error output
- DNS answer consistency and resolver timing
- ping packet loss and latency spread
- MTR packet loss and unstable hops
- traceroute path changes
- curl DNS/connect/TLS/first-byte/total timing
- proxy/VPN/firewall logs for the same UTC timestamps

See `docs/TEST_PROCEDURE.md` and `docs/JIRA_ARTIFACTS.md` for the full checklist.
