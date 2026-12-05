# Ontology design

The ontology is the contract between business language and physical data. The agent never reasons about tables directly: it resolves the analyst's words to **entities**, finds **relationships** between them, and asks each relationship's **implementation** for rows.

## Concepts

| Concept | Stored in | Purpose |
|---|---|---|
| Domain | `domains` | A security discipline (VM, SOC, TPRM). Has keywords used for intent detection, a colour and an icon. Adding a domain is configuration, not code. |
| Data table | `data_tables` | Registry of physical tables that may be queried (`entity`, `link` or `meta`). The SQL allowlist is built from this registry plus live column metadata. |
| Entity | `ontology_entities` | A business concept (Application, Security Incident, Third Party) mapped to one source table and primary key, with synonyms, a business definition, a primary domain and optional secondary domains. |
| Attribute | `ontology_attributes` | A column of the entity's table, with a description, synonyms and an "important" flag that feeds term resolution. Attributes are auto-discovered from the table and can be described in the UI. |
| Relationship | `ontology_relationships` | The **semantic** link: `source -[NAME]-> target`, cardinality, domain, description and active flag. Key: `source.name.target` in lower case, for example `application.has_vulnerability.vulnerability`. |
| Relationship implementation | `relationship_implementations` | **How** the relationship resolves: a read-only SQL query returning `source_key` and `target_key` columns, the provider, join keys and a version. Changing the SQL creates a new version and deactivates the old one. |

Keeping the semantic relationship separate from its implementation means the meaning can stay stable while the physical data moves (a new warehouse, a renamed table, a Starburst or Snowflake provider), and every change is versioned.

## Domain packs

Each domain is a folder under `admin/api/admin_api/domains/<domain>/`:

```
ontology.yaml      domain metadata, table registry, entities, attributes, relationships + SQL
capabilities.yaml  analytical capabilities (see analytical-capabilities.md)
playbooks.yaml     optional domain playbooks (shared ones live in _shared/)
```

`python -m admin_api.seed.load_domains` upserts every pack. Records edited in the UI are marked `is_custom` (entities, relationships) or carry a higher version (capabilities, playbooks) and are **not** overwritten unless `--force` is passed.

Example relationship:

```yaml
- name: HAS_VULNERABILITY
  source: application
  target: vulnerability
  cardinality: one-to-many
  description: An application has vulnerabilities detected on it.
  implementation:
    source_key: application_id
    target_key: vulnerability_id
    sql: |
      SELECT a.application_id, v.vulnerability_id
      FROM secdata.applications a
      JOIN secdata.vulnerabilities v ON a.application_id = v.application_id
```

## The shipped ontology

23 entities and 28 relationships across three domains, including cross-domain bridges:

* **Vulnerability Management:** application, vulnerability, server, application_owner, team, business_service (also TPRM), remediation, security_finding.
* **SOC:** security_incident, security_alert, detection_rule, threat_actor, ioc, security_event, asset, user.
* **TPRM:** third_party (`secdata.vendors`), vendor (`secdata.vendor_companies`), assessment, security_control, risk_finding, contract, remediation_action.
* **Bridges:** `asset CORRESPONDS_TO server` links SOC telemetry to the server inventory, and `business_service` is shared by applications (VM) and third parties (TPRM). The agent uses these paths for cross-domain discovery.

`secdata.risk_exceptions` is deliberately **not** in the ontology. It exists to demonstrate onboarding a new dataset from the UI (see the README walkthrough).

## Resolution

`OntologyService.resolve_terms` stems the question and matches it against entity names, synonyms and the synonyms of important attributes, scoped to the detected domains. `relationships_among` returns relationships between the resolved entities, and `find_paths` does a breadth-first search (up to `agent.max_relationship_hops`) across domains.

`execute_relationship` wraps the implementation as a subquery and filters it by source (or target) IDs:

```sql
SELECT r.* FROM (<implementation>) AS r WHERE r.<source_key> = ANY(:source_ids)
```

## Query safety

Every query, whether it comes from a relationship implementation, a capability, a playbook step, the explorer or the LLM, goes through the same path:

1. **Validation** (`shared/python/secforce_shared/data_access/sql_validator.py`, sqlglot): exactly one statement, which must be a SELECT, UNION, INTERSECT or EXCEPT. DML, DDL, `SELECT INTO`, locking clauses and functions such as `pg_sleep`, `pg_read_file` and `dblink` are rejected. Every table must be in the registry and every column must exist on a referenced table.
2. **Execution** (`shared/python/secforce_shared/data_access/executor.py`) on the analytics connection, which is a read-only role in the default setup. The transaction is `READ ONLY`, there is a statement timeout and a row limit, and parameters are always bound (`:as_of`, `:since`, `:ids`).
3. **Logging**: each query records its purpose, the tables it read, row count, duration and status. These appear in the investigation trace and in every insight's "SQL executed" section.

## Adding a dataset

1. Load the table into the analytics schema (`secdata` by default) and grant SELECT to the reader role.
2. In **Ontology → New entity**, choose the table. Columns become attributes. Add synonyms so analysts' words resolve to it.
3. Add relationships, either from **New relationship** or by dragging between two entities in the graph. Use **Validate & preview** to check the SQL against the governed executor before saving.
4. Ask a question in Chat. The agent resolves the new entity, and when no catalogued capability fits it runs a validated ad-hoc query over the new relationship.
5. Optionally, write a capability that requires the new entity, so the analysis is repeatable and can be scheduled.
