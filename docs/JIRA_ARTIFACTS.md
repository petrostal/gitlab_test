# Jira artifacts guide

Attach the generated archive:

```text
artifacts/<run-id>.tar.gz
```

The archive contains all logs for one diagnostic run.

## Important files

| File | Purpose |
| --- | --- |
| `summary.md` | Human-readable run summary and command status table |
| `manifest.json` | Machine-readable run state, command list, paths, and status |
| `input.json` | Exact form input used for the run |
| `00-metadata.json` | Host, platform, Python, selected image, network profile, and proxy environment |
| `00-environment.txt` | Readable environment summary |
| `00-preflight.json` | Tool and runtime availability detected before diagnostics |
| `01-runtime-version.txt` | Docker, Podman, or containerd version output |
| `02-runtime-info.txt` | Runtime information or plugin list |
| `03-scutil-proxy.txt` | macOS proxy configuration, when available |
| `04-ifconfig.txt` | Network interfaces |
| `05-netstat-rn.txt` | Routing table |
| `06-route-registry.txt` | Route selected for the registry host |
| `10-dns-registry-default.txt` | DNS lookup via system resolver |
| `10-dns-registry-cloudflare.txt` | DNS lookup via `1.1.1.1` |
| `10-dns-registry-google.txt` | DNS lookup via `8.8.8.8` |
| `12-dns-consistency.txt` | Repeated DNS answers for consistency checks |
| `20-ping-registry.txt` | Latency and packet loss to registry host |
| `21-ping-gitlab.txt` | Latency and packet loss to GitLab web host |
| `30-traceroute-registry.txt` | Route to registry host |
| `31-traceroute-gitlab.txt` | Route to GitLab web host |
| `40-mtr-registry.txt` | MTR report for registry host |
| `41-mtr-gitlab.txt` | MTR report for GitLab web host |
| `50-curl-registry-v2-head.txt` | Verbose HEAD request to registry `/v2/` |
| `51-curl-registry-v2-timing.txt` | Single curl timing line for registry `/v2/` |
| `52-curl-registry-v2-timing-repeated.txt` | Repeated curl timing samples |
| `60-image-pull.txt` | Full runtime output for the image pull attempt |

## What to look for

### Pull output

Review `60-image-pull.txt` first.

Useful signs:

- timeout while downloading layers
- TLS handshake failure
- DNS resolution failure
- authentication or permission failure
- proxy error
- connection reset
- no route to host
- unexpected EOF
- slow layer download

Authentication and permission failures are usually not network issues unless they only occur through a proxy/VPN path.

### DNS

Compare default resolver output with `1.1.1.1` and `8.8.8.8`.

Useful signs:

- default resolver timeout
- inconsistent answers across repeated checks
- large query time from default resolver only
- internal DNS returning different addresses from public DNS

### Ping and MTR

Useful signs:

- packet loss to final destination
- latency spikes
- high standard deviation
- loss beginning at the first VPN or office gateway hop
- route instability between repeated tests

Intermediate-hop loss can be normal if later hops have no loss. Prioritize loss that continues to the destination.

### Curl

`401 Unauthorized` from `/v2/` is normally acceptable because the endpoint is reachable and requires auth.

Useful signs:

- DNS time much larger for affected users
- connect time much larger for affected users
- TLS timeouts or certificate interception issues
- first byte much slower only through VPN/proxy
- total time inconsistent across repeated checks

## Attach with external evidence

If available, attach:

- VPN client logs for the same UTC window
- firewall or secure web gateway logs for registry host
- proxy logs for `REGISTRY_HOST` and `GitLab web host`
- endpoint security logs
- screenshots of user-visible Docker/Podman errors
- GitLab registry logs if the registry is self-hosted

## Suggested Jira comment

```text
Ran GitLab registry pull diagnostics with attached artifact archive.

Run ID:
Tested user:
Network profile:
Runtime:
Image:
Registry host:
GitLab host:
UTC timestamp:

Result:
Network indicators:
DNS indicators:
MTR/traceroute indicators:
Proxy/VPN/firewall indicators:
Next action:
```
