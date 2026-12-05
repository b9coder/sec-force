"""Unit tests: finding the grouping a question asks for and whether a capability covers it (no database)."""
from types import SimpleNamespace as NS

from secforce_agent.agents.grouping import covers, detect, entity_words, vocabulary


def _attr(name, data_type="string", synonyms=(), important=False, pk=False):
    return NS(name=name, column_name=name, data_type=data_type, synonyms=list(synonyms), is_important=important, is_primary_key=pk)


ENTITIES = [
    NS(key="vulnerability", domain="vulnerability", source_table="secdata.vulnerabilities", attributes=[
        _attr("vulnerability_id", pk=True),
        _attr("title", important=True),
        _attr("component", important=True, synonyms=["components", "library", "libraries", "package", "packages", "software component"]),
        _attr("category", important=True, synonyms=["vulnerability type", "type of vulnerability"]),
        _attr("scanner", synonyms=["scanning tool"]),
        _attr("cve_id", important=True, synonyms=["cve", "cves"]),
        _attr("detected_at", data_type="datetime", important=True, synonyms=["found"]),
        _attr("internal_ref"),  # neither important nor described: not a grouping
    ]),
    NS(key="application", domain="vulnerability", source_table="secdata.applications", attributes=[
        _attr("name", important=True), _attr("business_unit", synonyms=["bu", "line of business"]),
    ]),
]
VOCAB = vocabulary(ENTITIES)
WORDS = entity_words([NS(key="vulnerability", name="Vulnerability", synonyms=["vuln", "vulns"]), NS(key="vendor", name="Vendor", synonyms=[])])


def test_vocabulary_keeps_described_text_attributes_only():
    names = {g.attribute for g in VOCAB}
    assert {"vulnerability.component", "vulnerability.category", "vulnerability.scanner", "vulnerability.cve_id", "application.business_unit"} == names


def test_owner_question_asks_for_components():
    g = detect("Vulns related to which components are taking longer time to fix", VOCAB)
    assert g.attribute == "vulnerability.component" and g.label == "component" and g.matched == "components"


def test_phrasings():
    assert detect("time to fix by library", VOCAB).label == "component"
    assert detect("Which software components are slowest to patch?", VOCAB).label == "component"
    assert detect("Show remediation per scanner", VOCAB).label == "scanner"
    assert detect("Which vulnerability types do we fail to fix?", VOCAB).label == "category"
    assert detect("top 5 CVEs across the estate", VOCAB).label == "cve"
    assert detect("remediation rate by business unit", VOCAB).label == "business unit"


def test_entity_level_and_plain_questions_have_no_grouping():
    for q in ("Which applications are not remediating vulnerabilities effectively?", "Which teams have the most overdue critical vulnerabilities?",
              "Is our mean time to remediate getting worse?", "Are there vulnerabilities in the openssl component?",
              "Which vulnerabilities were found last week?"):
        assert detect(q, VOCAB) is None, q


def test_a_value_word_before_an_entity_is_not_a_grouping():
    vocab = vocabulary([NS(key="assessment", domain="third_party", source_table="secdata.assessments",
                           attributes=[_attr("status", important=True, synonyms=["overdue", "completed"])])])
    assert detect("Which vendors have overdue remediation actions?", vocab, WORDS) is None
    assert detect("Which overdue vulnerabilities matter most?", vocab, WORDS) is None
    assert detect("Show assessments by status", vocab, WORDS).label == "status"
    tiers = vocabulary([NS(key="vendor", domain="third_party", source_table="secdata.vendors",
                           attributes=[_attr("criticality", important=True, synonyms=["critical vendor", "tier"])])])
    assert detect("Which critical vendors have missing or expired assessments?", tiers, WORDS) is None
    assert detect("Overdue findings by tier", tiers, WORDS).label == "criticality"


def test_covers_by_dimension_or_ranked_column():
    g = detect("which components take longest to fix", VOCAB)
    assert covers({"dimensions": ["cve", "component"]}, g)
    assert covers({"dimensions": [], "parameters": {"id_column": "component"}}, g)
    assert not covers({"dimensions": ["application", "team"], "parameters": {"id_column": "application_id"}}, g)
    cve = detect("which CVEs are spreading", VOCAB)
    assert covers({"dimensions": ["cve"]}, cve)
    bu = detect("by business unit", VOCAB)
    assert covers({"dimensions": ["team", "business_unit"]}, bu)
