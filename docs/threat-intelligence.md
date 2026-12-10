# Threat intelligence: CISA KEV and FIRST EPSS

SecForce uses two external feeds to enrich the vulnerability signals it already produces:

* **CISA Known Exploited Vulnerabilities (KEV).** This is evidence that a CVE has been exploited in the wild. It does not prove that exploitation is widespread.
* **FIRST Exploit Prediction Scoring System (EPSS).** This is the estimated probability of exploitation activity against a CVE in the next 30 days, with a percentile. It is not a prediction that a particular application will be compromised.

Everywhere but one capability, neither feed creates signals of its own: each adds evidence to the signals that internal data already produces, and can raise their priority. The exception is **VM-030 Exploitation Likelihood Exposure** (added on 2026-12-10 at nj's request), which answers "which of our vulnerabilities are most likely to be exploited" from the two feeds directly; see section 3.

## 1. Ingestion (Admin Portal, External Data Sources)

Each source is configured and monitored under **Admin, Data & configuration, External Data Sources** (`/admin/external-sources`).

| Source | Endpoint | Default schedule | Stale after | Full reconciliation |
|---|---|---|---|---|
| CISA KEV | `https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json` | daily, 21:00 UTC | 72 h | every sync (the feed is a full catalog) |
| FIRST EPSS | `https://api.first.org/data/v1/epss` | daily, 14:30 UTC, after FIRST's daily publication (about 13:30 UTC) | 48 h | every 7 days |

For each source, the page shows:

* name, description, provider, endpoint and data elements;
* sync frequency;
* last successful sync, last attempted sync and next scheduled sync;
* status: Active, Syncing, Failed or Disabled, plus Stale;
* records retrieved, inserted, updated and unchanged;
* the most recent error;
* the sync history: trigger, mode, status, duration, counts, HTTP attempts and error;
* an audit trail of configuration changes and manual refreshes.

Admins can:

* change the interval, the start time, the stale threshold and how often a full reconciliation runs;
* enable or disable the source;
* press **Refresh Now**.

### Sync workflow (`secforce_shared.threat_intel.sync.run_sync`)

Scheduled runs, Refresh Now, the bootstrap and snapshot loads all use the same workflow:

1. **One run at a time.** The sync takes a per-source PostgreSQL advisory lock, so runs of the same source never overlap, even across processes. A second Refresh Now gets HTTP 409.
2. **Run recorded.** The run is recorded as running, and the source shows Syncing. Progress messages are added to the run's log.
3. **Fetch and validate.** Everything is fetched and validated before anything is written:
   * Network errors, HTTP 429 and 5xx responses are retried with exponential backoff, honouring `Retry-After`. Attempts are counted on the run.
   * KEV checks:
     * the payload has the expected shape;
     * every CVE id and date is valid;
     * the catalog is not truncated. A catalog with fewer than 90% of the stored records is refused.
   * EPSS checks:
     * the API status is OK;
     * scores and percentiles are within 0 to 1;
     * score dates are plausible.
4. **Write in one transaction.** One transaction does three things:
   * upserts the records;
   * recomputes the CVE-to-product mapping;
   * publishes the source's freshness for agents.

   A failure at any point rolls back, so the last successfully ingested dataset is never changed by a failed or partial sync. If one EPSS batch fails, nothing from that run is written.
5. **Outcome recorded.** The run and the source are updated with the status, counts, source version and error, and the next scheduled time is computed.

The scheduler is a background thread in the Admin API (`DueSourceRunner`). It runs each enabled source whose `next_run_at` has passed. The database holds the schedule, and the advisory lock prevents overlaps. The scheduler respects `SCHEDULER_ENABLED`. At startup it marks runs left open by a stopped process as failed.

### Incremental and full syncs

* **KEV.** Every sync reads the whole catalog. The KEV feed is published as a full catalog, so there is no incremental KEV read.
  * New CVEs are inserted.
  * Changed records are updated, detected by a content hash.
  * Records CISA no longer lists are kept and marked `removed_at`.
* **EPSS.**
  * Incremental: the latest scores of the inventory's CVEs, plus the 30-day series of CVEs with no history yet.
  * Full: the 30-day series of every CVE, plus the scores 60 and 90 days back.
  * Scope: only CVEs present in the vulnerability inventory. FIRST asks API users not to mirror the whole dataset through the API.

### Tables (`secdata`, read by agents through the governed allowlist)

| Table | Content |
|---|---|
| `threat_intel_kev` | One row per KEV CVE. Columns: vendor/project, product, name, description, date added, required action, due date, ransomware use, notes, CWEs, catalog version. Provenance: source URL, content hash, first seen, last seen, updated and removed timestamps, and the run that wrote it. |
| `threat_intel_epss` | One row per CVE and score date: EPSS, percentile, model version, source URL, ingestion time and run id. Earlier dates are never overwritten. |
| `threat_intel_sources` | What agents read about each feed: version, publication and fetch time, status, enabled, stale threshold and last error. |
| `threat_intel_applicability` | NVD affected products and version ranges, from the committed snapshot. |
| `threat_intel_mapping` | Whether each inventory CVE affects the installed product and version: mapped, product mismatch, version not affected, version unverified, unmapped component or no intel. |

The configuration and sync history are kept in `external_data_sources` and `external_source_runs` (migration `d6e7f8a9b0c1`).

### Adding a source

To add a source such as NVD, OSV or vendor advisories:

1. Add a `Source` subclass in `secforce_shared/threat_intel/sources.py` with `defaults`, `fetch`, `from_snapshot`, `write` and `record_count`.
2. Register it in `SOURCES`.

The sync engine, scheduler, Admin API and Admin Portal page pick it up without changes.

### Bootstrap, tests and offline use

`python -m secforce_shared.threat_intel.ingest` runs during `admin/api/scripts/bootstrap.sh`. It does four things:

1. creates the tables;
2. seeds the source configuration;
3. loads NVD applicability from the committed snapshot (`threat_intel/snapshot/threat_intel_snapshot.json`);
4. syncs each source that is empty or stale. If the live feed fails, it loads the snapshot through the same workflow.

The test suites use `--mode snapshot`, so they are deterministic and do not need the network.

To rebuild the snapshot, run `--refresh-snapshot`. NVD is slow without `NVD_API_KEY`; that key is read from the environment only.

## 2. Enrichment of signals

Enrichment happens after a capability's signals are built (`agent/secforce_agent/analytics/threat_intel.py`, called from `run_capability`).

1. **Scope.** The agent reads the open vulnerabilities behind each signal, restricted to the signal's working set when there is one.
2. **Mapping.** Only findings whose CVE is confirmed to affect the installed product and version are enriched (`mapping_status = mapped`). For this, the NVD vendor and product must equal the inventory's CPE, and the installed version must be in an affected range. Other findings are listed with the reason and not used.
3. **Priority.** Points are added to the signal's priority, never subtracted, with a cap of 25:

   | Condition | Points |
   |---|---|
   | KEV-listed finding | +12 |
   | Ransomware use | +3 |
   | KEV on an internet-facing application | +3 |
   | KEV on a critical application | +3 |
   | EPSS of at least 50% | +8 (+3 alongside KEV) |
   | EPSS of at least 10% | +4 |
   | Rising EPSS | +2 |
   | Aging or overdue critical finding with KEV or high EPSS on a critical application | +4 |

   A KEV finding is never downgraded by a low EPSS score.
4. **Ranking capabilities.** VM-026, VM-027 and VM-029 also multiply each finding's risk score by a threat weight:
   * KEV: 2.0, or 2.25 with ransomware use;
   * high EPSS: 1.5;
   * elevated EPSS: 1.2;
   * a rising trend multiplies the weight by 1.1.

   The weight is the larger of the KEV and EPSS weights, so a low EPSS score never lowers a KEV finding.
5. **Explanation.** The signal card's threat intelligence block shows:
   * the internal evidence;
   * KEV and EPSS side by side, with their meaning;
   * why the priority changed, with points per reason;
   * the threat-informed next action;
   * source links, versions and timestamps;
   * a drill-down by CVE, application, component and server.

## 3. VM-030 Exploitation Likelihood Exposure

The one capability built on KEV and EPSS themselves, for questions such as "find all vulns which will be exploited in the next
30 days". It runs the `recommendation_analysis` playbook with `threat_intel: true` and `exploitation_outlook: true`:

1. The open findings get their KEV and EPSS evidence (`threat_intel_factors`), only where the CVE is confirmed on the installed
   product and version.
2. `exploitation_outlook` gives each finding an exploitation likelihood: 1.0 on KEV (whatever its EPSS score), otherwise its
   EPSS score. It counts the KEV findings still open, the findings with EPSS of at least 10% (and 50%), those on
   internet-facing or critical applications, how many applications each CVE is open on, and the expected number of CVEs
   with exploitation activity in the next 30 days (the sum of EPSS over the confirmed CVEs not on KEV).
3. Findings with a likelihood of at least 10% are ranked by likelihood × application criticality × exposure (×1.25 for
   ransomware use). Each states why: the evidence, exposure, criticality, CVE spread, rising EPSS, days past SLA.

The text keeps the rules above: no finding is said to "will be exploited"; EPSS is a likelihood of exploitation activity
anywhere, not a prediction that these applications will be compromised; unmapped findings and stale feeds are disclosed
and never read as low risk. It is predictive without a backtest because the likelihoods are the feeds', not a model of ours.

Questions with forward-looking wording ("will be exploited", "next 30 days") are not record requests: they go to the
capabilities, and VM-030's keywords (exploit, exploited, exploitation, in the wild, CISA KEV, EPSS…) select it. VM-022
(SLA breach prediction) now matches only SLA wording, not "next 30 days" alone.

### Freshness and missing intelligence

Agents read only the local tables. They never call the feeds during analysis. Each enrichment carries `freshness` for KEV and EPSS, which is one of current, stale, failed, disabled or unavailable, together with `limitations` written in plain language.

When a source is stale, failed, disabled or not loaded, the limitation is shown:

* on the signal card;
* in the narrative brief;
* in the capability's calculations.

A missing KEV entry or EPSS score is never read as evidence that a finding is not exploited.

## Tests

| Suite | Covers |
|---|---|
| `shared/python/tests/test_external_sources.py` | Insert, update and unchanged counts; no duplicates; EPSS history kept; failures keep the last good data; truncated or invalid catalogs refused; retries with `Retry-After`; partial EPSS failure; concurrent refresh refused; interrupted runs; schedule anchoring; snapshot loads |
| `tests/e2e/test_external_sources.py` | Admin API listing, validated and audited configuration, Refresh Now (202 then 409), sync history |
| `agent/tests/test_threat_intel.py` | Mapping rules, KEV never downgraded, wording, enrichment without new signals, drill-down, threat weight, freshness and stale disclosure |
| `shared/web/src/__tests__/ThreatIntel.test.tsx`, `admin/web/src/__tests__/ExternalSources.test.tsx` | Signal card and Admin Portal page |
