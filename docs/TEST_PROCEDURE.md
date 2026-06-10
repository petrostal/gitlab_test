# Test procedure

Use this checklist when working with the affected user.

## 1. Collect basic context

Ask the affected user for:

- full affected image reference
- container runtime: Docker, Podman, or containerd
- exact error message from the failed pull
- approximate UTC timestamp of recent slow or failed pulls
- whether they were on VPN, office network, home network, or a specific ISP
- whether a proxy, VPN client, firewall, security gateway, or endpoint security product is active
- whether any unaffected user can pull the same image from the same network

## 2. Confirm prerequisites

Run:

```bash
cd /Users/firstlast/D/gitlab_test
./run.sh
```

If `mtr` is missing, install it first:

```bash
echo "$SHELL"
```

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

Click `Recheck tools` in the web app. Do not start diagnostics until the app shows `mtr ready`.

## 3. Run affected scenario

Fill the form:

- `IMAGE`: affected image
- `REGISTRY_HOST`: registry hostname
- `GitLab web host`: GitLab host for the registry
- `Tested username`: affected user
- `Network profile`: current network condition
- `Runtime`: runtime used by the affected user
- `Notes`: VPN name, ISP, office, proxy/firewall hints, Jira timestamps

Start diagnostics and wait until the run status is `completed` or `failed`.

Even a failed run creates artifacts. Attach the generated archive if it captured useful failure context.

## 4. Repeat comparison scenarios

Use the same image and registry host where possible.

Recommended matrix:

| Scenario | Purpose |
| --- | --- |
| affected user on VPN | Check VPN path, proxy, split tunnel, and policy issues |
| affected user off VPN | Separate VPN problems from local ISP/home network problems |
| affected user on office network | Check corporate network or security gateway behavior |
| unaffected user on same network | Separate user/device-specific issues from network-wide issues |
| unaffected user on another network | Establish baseline GitLab/registry behavior |

## 5. Review generated summary

Open:

```text
artifacts/runs/<run-id>/summary.md
```

Prioritize:

- non-zero image pull exit code
- Docker/Podman/containerd authentication or TLS errors
- DNS lookup failures or inconsistent answers
- ping packet loss
- high latency spread
- MTR loss beginning at an early hop
- MTR route changes between affected and unaffected users
- curl DNS/connect/TLS/first-byte timings that are much worse for affected users

## 6. Collect external logs

For the same UTC timestamps as the run:

- VPN client logs
- proxy logs
- firewall/security gateway logs
- endpoint security logs
- GitLab registry logs, if this is self-hosted GitLab
- ISP or office network incident notes, if available

## 7. Jira update template

```text
Tested image:
Registry host:
GitLab host:
Affected user:
Runtime:
Network profile:
UTC test timestamp:

Reproduced: yes/no
Pull result:
DNS result:
Ping result:
MTR result:
Traceroute result:
Curl /v2/ result:
Proxy/VPN/firewall findings:

Artifacts attached:
- <run-id>.tar.gz
- proxy/firewall/VPN logs, if any
```
