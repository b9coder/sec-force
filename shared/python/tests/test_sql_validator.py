from secforce_shared.data_access.sql_validator import validate_sql

ALLOW = {
    "secdata.applications": {"application_id", "name", "criticality", "team_id"},
    "secdata.vulnerabilities": {"vulnerability_id", "application_id", "severity", "detected_at", "remediated_at"},
}


def test_simple_select_ok():
    r = validate_sql("SELECT a.application_id, a.name FROM secdata.applications a", ALLOW)
    assert r.ok, r.errors
    assert r.tables == ["secdata.applications"]


def test_join_cte_and_aggregates_ok():
    sql = """
    WITH open_v AS (SELECT v.application_id, COUNT(*) AS n FROM secdata.vulnerabilities v
                    WHERE v.remediated_at IS NULL GROUP BY v.application_id)
    SELECT a.name, o.n FROM secdata.applications a JOIN open_v o ON o.application_id = a.application_id
    WHERE a.criticality = :crit ORDER BY o.n DESC
    """
    r = validate_sql(sql, ALLOW)
    assert r.ok, r.errors


def test_default_schema_applies():
    assert validate_sql("SELECT name FROM applications", ALLOW).ok


def test_rejects_writes_and_ddl():
    for sql in [
        "DELETE FROM secdata.applications",
        "UPDATE secdata.applications SET name = 'x'",
        "INSERT INTO secdata.applications (name) VALUES ('x')",
        "DROP TABLE secdata.applications",
        "CREATE TABLE secdata.x AS SELECT 1",
        "TRUNCATE secdata.applications",
    ]:
        r = validate_sql(sql, ALLOW)
        assert not r.ok, sql


def test_rejects_multiple_statements():
    r = validate_sql("SELECT name FROM secdata.applications; DROP TABLE secdata.applications", ALLOW)
    assert not r.ok
    assert any("one statement" in e for e in r.errors)


def test_rejects_tables_outside_allowlist():
    r = validate_sql("SELECT * FROM public.app_settings", ALLOW)
    assert not r.ok
    assert any("Table not allowed" in e for e in r.errors)
    assert not validate_sql("SELECT usename FROM pg_catalog.pg_user", ALLOW).ok


def test_rejects_unknown_columns():
    r = validate_sql("SELECT a.password_hash FROM secdata.applications a", ALLOW)
    assert not r.ok
    assert any("Column not allowed" in e for e in r.errors)


def test_rejects_dangerous_functions():
    assert not validate_sql("SELECT pg_sleep(10) FROM secdata.applications", ALLOW).ok
    assert not validate_sql("SELECT pg_read_file('/etc/passwd') FROM secdata.applications", ALLOW).ok


def test_rejects_select_into_and_locking():
    assert not validate_sql("SELECT name INTO secdata.copy FROM secdata.applications", ALLOW).ok


def test_empty_and_garbage():
    assert not validate_sql("", ALLOW).ok
    assert not validate_sql("SELEC name FROM", ALLOW).ok
