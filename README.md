# Hublist

A Python tool that aggregates, cleans and verifies DC++ hub lists from multiple sources, published as a
static site: **[The DCNF Hublist](https://dcnf.github.io/Hublist/)**.

## Features

- **Multi-source aggregation**: downloads hub lists from several online sources (`own`, previous
  published `internal` list, `external` lists and optional local files)
- **Smart deduplication**: merges duplicate hubs by address, failover addresses and (for NMDC/DCHUB
  hubs) matching name/description/encoding — transitively, with a deterministic merge order
- **Hub verification** (optional): pings hubs with the [DCPing tool](https://github.com/DCNF/dcping)
  and keeps their live metadata
- **Retention policy**: offline hubs are removed only when they were already offline in the previous
  list *and* no external/own source still references them (by address or failover)
- **Deterministic output**: stable ordering, normalized numeric fields, empty attributes omitted;
  generates `hublist.xml` and its compressed `hublist.xml.bz2` twin
- **Static web frontend**: search, sort, pagination and hub detail dialog, no build step, strict CSP
- **Automation**: daily GitHub Actions workflow that regenerates the hub list and commits it, guarded
  by a sanity check

## Repository layout

```
hublist.py                 Entry point kept for compatibility: `python3 hublist.py`
hublist/                   Python package (standard library only)
  cli.py                   argparse, logging, orchestration
  config.py                Sources, defaults, hublist metadata
  domain/                  Pure rules: hub entity, addresses/protocols, dedup/merge/retention
  application/pipeline.py  Build pipeline: load, normalize, dedup, ping, retain, sort
  infrastructure/          I/O adapters: HTTP/local sources, dcping, XML/bz2 codec
index.html  styles.css     Static site (GitHub Pages, served from the repository root)
js/                        Vanilla ES modules: model (pure), API, UI rendering, app wiring
vendor/                    Self-hosted Pico CSS 2.1.1 (MIT, see vendor/PICO-LICENSE.txt)
tests/                     pytest suites + fixtures + golden file
tests/frontend/            Node test runner suites (model logic and static guards)
scripts/fetch-dcping.sh    Download a pinned DCNF/dcping release (SHA-256 verified)
hublist.xml(.bz2)          Published hub list data
ownDataHublist.xml         Curated hubs added through GitHub issue submissions
```

## Installation

### Prerequisites

- **Python 3.11 or higher** — the aggregator uses the standard library only (no runtime dependency)
- [Go](https://go.dev/) 1.26+ — optional, only to build [DCNF/dcping](https://github.com/DCNF/dcping)
  from source

### Installing DCPing (optional)

Hub verification uses the [`DCNF/dcping`](https://github.com/DCNF/dcping) fork — the pinger extracted
from go-dcpp into a standalone module (`github.com/DCNF/dcping`, Go 1.26+, output compatible with
upstream dcping v0.26.0+).

```bash
# Recommended: download a pinned release archive and verify its SHA-256 checksum
scripts/fetch-dcping.sh ./dcping
# DCPING_VERSION selects the release tag (default: v0.27.0)

# Alternative: install the pinned release from source
go install github.com/DCNF/dcping/cmd/dcping@v0.27.0
```

The script downloads `dcping_<version>_<os>_<arch>.tar.gz` and `checksums.txt` from the
[DCNF/dcping releases](https://github.com/DCNF/dcping/releases) (Linux/macOS, amd64/arm64).

## Usage

```bash
# Without verification (dedup + filtering only)
python3 hublist.py

# With hub verification
python3 hublist.py --ping-tool /path/to/dcping

# From the installed package
uv run hublist --no-ping
python3 -m hublist --no-ping
```

Available options (`python3 hublist.py --help`):

| Option | Description |
|---|---|
| `--ping-tool PATH` | Path to the DCPing executable (hub verification) |
| `--no-ping` | Skip hub verification even if a ping tool is provided |
| `--timeout SECONDS` | Network timeout in seconds (default: 10) |
| `--output FILE` | Output XML filename (default: `hublist.xml`); the `.bz2` twin is written next to it |
| `--max-ping-workers NUM` | Maximum concurrent ping workers (default: 5) |
| `--ping-timeout SECONDS` | Ping timeout per hub in seconds (default: 15) |
| `--skip-unchanged` | Keep the existing files when the hub payload is unchanged (ignores `Generated`) |
| `--own-file PATH` | Read the `own` list from a local file instead of its URL |
| `--internal-file PATH` | Read the previous published list from a local file instead of its URL |
| `--verbose`, `-v` | Enable verbose output |
| `--version` | Print the version |

`hublist.py` and the `hublist/` package share the same directory name: Python always resolves the
package at import time, so the script entry point simply delegates to `hublist.cli:main`.

## How it works

### 1. Download phase

Each source is loaded and tagged with its origin: `own` (curated list), `internal` (previously
published list) or `external` (third-party lists). bz2 payloads are detected by their magic bytes
(`BZh`) and decompressed with a bounded output size (64 MiB). HTTP downloads retry twice with
exponential backoff; 4xx responses are not retried. Local files can be used instead of the `own` and
`internal` URLs with `--own-file` / `--internal-file`.

Configured sources live in [hublist/config.py](hublist/config.py):
`OWN_HUBLIST`, `INTERNAL_HUBLIST`, `EXTERNAL_HUBLISTS`, `LOCAL_HUBLISTS`.

### 2. Processing phase

1. **Parsing**: extracts `<Hub>` attributes; hubs with an invalid address or unsupported
   encoding/scheme are skipped without aborting the run
2. **Normalization**: scheme and host lowercased, default port `411` added when missing, ADC keyprint
   queries (`?kp=…`) preserved case-sensitively, encoding labels canonicalized
   (`CP 1250`/`windows-1250` → `CP1250`, `utf8` → `UTF-8`), numeric fields normalized
   (`0.000000` → `0`), self-referencing failovers removed
3. **Filtering**: DC schemes require a supported NMDC encoding (`UTF-8`, `CP1250`–`CP1257`,
   `GB18030`); ADC/ADCS hubs are forced to `UTF-8`
4. **Deduplication**: hubs are grouped by address identity `(scheme, host, port)` (query excluded),
   by failover identities, or — for DC hubs only — by identical non-empty
   `Name` + `Description` + `Encoding`. Groups are merged transitively (union-find):
   - the group `_source` tag is the best one present (`own` > `external` > `internal`)
   - data precedence is `internal` > `external`/`own`; a missing value never overrides a present one
   - failovers are unioned, excluding the addresses of the merged hubs themselves
   - the representative address is the highest-priority protocol (`adcs` + `kp=`, `adcs`, `adc`,
     `dchubs`/`nmdcs`, `dchub`/`nmdc`), then the most trusted source, then lexicographic order
   - the merge is order-independent: any permutation of sources or ping completions yields the same
     output

### 3. Verification phase (optional)

If a ping tool is provided, hubs are pinged concurrently.

**dcping values take priority over every aggregated value**: whenever dcping reports a non-empty
attribute, it overrides the value built from the hub lists. The one exception is `Encoding`: a dcping
encoding is used only when it is a supported label after canonicalization (`CP 1250` → `CP1250`
wins; an unknown label such as `UTF8MB4` is ignored and the aggregated encoding is kept). Attributes
dcping does not report (for example `Country`, `ASN`, `Minshare`) keep their aggregated value.

`dcping ping --out=json` prints one JSON object per address regardless of the outcome: `status` is
omitted for online hubs and is `"offline"` or `"error"` otherwise (with an optional `errcode`). Its
exit code is only a summary (`0` online, `2` protocol-level hub error, `1` offline/transport
failure), so stdout is parsed first and the exit code is only used as a fallback.

JSON fields are mapped to hub attributes: `addr[0]` → `Address`, the next distinct `addr` entry →
`Failover`, `name` → `Name`, `desc` → `Description`, `email`, `website`, `encoding`, `soft.name` →
`Software`, `users` → `Users`, `share` → `Shared`, `errcode` → `ErrCode`; keyprints (`kp`) are
ignored. The `status` values below are mapped to the hublist `Status` attribute:

| Ping result | Behaviour |
|---|---|
| no `status` (online) | Live merge: every non-empty attribute returned by dcping overrides the aggregated hub; `Failover` added; `Status="Online"` |
| `"status": "offline"` | `Status="Offline"`, hub kept with its metadata |
| `"status": "error"` + `"errcode": 226` (hub full) | Hub removed |
| `"status": "error"` (other code, e.g. 220/222/230) | Live merge of the reported attributes, `Status="Error"` (kept, logged; retention only drops `Offline` hubs) |
| Unreadable/empty output | `Status="Offline"`, hub kept |

Each ping uses a unique nickname (`DCNF-Hublist-<4 hex>`) to avoid nick collisions.

After pinging, hubs are re-grouped and **deduplication (phase 2)** merges duplicate results. The
retention rule is only applied when pings were performed: a hub is dropped if it is `Offline`, was
already `Offline` in the previous `internal` list (address or failover) and is not referenced
(address or failover) by any group whose best source is `own` or `external`.

### 4. Output generation

- `hublist.xml`: `<Hublist Name Address Generated>` (UTC, `%Y-%m-%d %H:%M:%S`), `<Hubs><Columns>` with
  the 22 columns, then one `<Hub>` per entry with non-empty attributes only, sorted deterministically
- `hublist.xml.bz2`: bz2 level 9 compression of the exact XML bytes
- Writes are atomic (temporary file + replace); `--skip-unchanged` keeps the existing XML file when the
  payload (hubs + columns, ignoring `Generated`) is unchanged and only rewrites the `.bz2` twin if it
  does not match the current XML

### Hub attributes and DC clients

The script processes these hub attributes: `Address`, `Name`, `Description`, `Users`, `Country`,
`Shared`, `Minshare`, `Minslots`, `Maxhubs`, `Maxusers`, `Reliability`, `Rating`, `Encoding`,
`Software`, `Website`, `Email`, `ASN`, `Operators`, `Bots`, `Infected`, `Status`, `Failover`.

Which attributes are used by the most-used DC clients:

- DC++: [dcpp/FavoriteManager.cpp#l322](https://sourceforge.net/p/dcplusplus/code/ci/66549d/tree/dcpp/FavoriteManager.cpp#l322)
- AirDC++: [modules/HublistManager.cpp#L58](https://github.com/airdcpp/airdcpp-windows/blob/c8e3dc4/airdcpp/airdcpp/modules/HublistManager.cpp#L58)
- EiskaltDC++: [dcpp/FavoriteManager.cpp#L255](https://github.com/eiskaltdcpp/eiskaltdcpp/blob/1d113ac/dcpp/FavoriteManager.cpp#L255)
- FlyLinkDC: [windows/PublicHubsFrm.cpp#L53](https://github.com/pavel-pimenov/flylinkdc-r6xx/blob/92daa92a/windows/PublicHubsFrm.cpp#L53)

AirDC++ and FlyLinkDC look attributes up by name and tolerate missing ones, which is why empty
attributes are omitted from the output. `dcping` does not report `ASN`, so `ASN` is never refreshed
by ping results (it keeps its aggregated value).

## Web frontend

The static site (`index.html`, `styles.css`, `js/`) reads `hublist.xml` client-side:

- Search (case- and diacritic-insensitive, multi-word), sortable columns, pagination (25 per page)
- Hub detail dialog with copy-to-clipboard and scheme-allowlisted links (`http`/`https` websites,
  `dchub`/`nmdc`/`adc` variants, `mailto` emails)
- Strict Content-Security-Policy meta tag (`default-src 'self'`); no inline scripts, no inline styles,
  no `innerHTML` for data (DOM APIs + `textContent` only)
- Accessibility: `aria-sort` on sortable columns, `aria-live` hub count, `aria-busy` on the list
  section, labelled dialog with focus return, `prefers-reduced-motion` support
- `Generated` timestamp displayed in the visitor's local time from its UTC value

Pico CSS is vendored in `vendor/pico.min.css` (v2.1.1, MIT license, see `vendor/PICO-LICENSE.txt`).
SHA-256 of the vendored file:
`fbc9a63fc9fc9f72d12fd7fc9806e11fa9f77ae4f9cad146b27003a1119ba3db`. To upgrade, download
`https://cdn.jsdelivr.net/npm/@picocss/pico@<version>/css/pico.min.css`, update the checksum above and
the static guard test (`tests/frontend/static-guards.test.js`) accordingly.

## Development

```bash
uv sync                                  # create the virtualenv and install the package (editable)
uv run ruff check . && uv run ruff format --check .
uv run mypy                              # hublist + tests
uv run pytest -q                         # unit, pipeline, golden corpus and CLI tests
node --test "tests/frontend/*.test.js"   # frontend model + static guards (Node 24, no dependency)
```

Python tooling is configured in `pyproject.toml` (uv, ruff, mypy, pytest); the frontend tests use the
Node built-in test runner (`package.json` holds no dependency).

## Continuous integration and data updates

- **CI** (`.github/workflows/ci.yml`): on push to `master` and on pull requests — Python 3.11 and 3.14
  jobs (ruff, format check, mypy, pytest) and a Node 24 job (frontend tests). Actions are pinned by
  commit SHA; Dependabot keeps them up to date (`.github/dependabot.yml`).
- **Hub list update** (`.github/workflows/update-hublist.yml`): daily at 03:37 UTC and on demand
  (`workflow_dispatch`). It installs `dcping` from the pinned `DCNF/dcping` release with
  `scripts/fetch-dcping.sh` (`DCPING_VERSION: v0.27.0`, checksum-verified — no Go toolchain
  needed), regenerates the list from the checked-out `ownDataHublist.xml` and `hublist.xml.bz2`
  (no Pages lag), runs a sanity check (the job fails, without committing, if the hub count drops
  below 70% or the online ratio falls by more than 15 points), then commits `hublist.xml` and
  `hublist.xml.bz2` if they changed.

Notes:

- The workflow needs `contents: write` (`GITHUB_TOKEN`). Branch protection rules or repository rulesets
  on `master` that block bot pushes would make it fail; disable them for this workflow or run the
  script locally instead.
- Commits pushed by `GITHUB_TOKEN` do not trigger other workflows, so `ci.yml` does not run on
  automated data commits.
- Hubs are pinged from GitHub Actions runners (Azure egress); some hubs block or throttle those IP
  ranges, which biases results towards `Offline`. The sanity check limits the impact; run the script
  from a residential connection to cross-check.
- Both `Users` and `Status` change every day, so data commits are expected to happen daily.

## License

This project is licensed under the GPLv2 or later license — see the [LICENSE](LICENSE) file for
details. Vendored third-party assets keep their own license (`vendor/PICO-LICENSE.txt`).
