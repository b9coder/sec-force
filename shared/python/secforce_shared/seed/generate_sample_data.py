"""Deterministic synthetic InfoSec dataset generator.

Creates schema `secdata` with Vulnerability Management, SOC and Third-Party Risk tables and
injects realistic patterns the analytical capabilities are designed to surface.

Usage:
    python -m secforce_shared.seed.generate_sample_data [--seed 42] [--as-of 2026-12-01] [--csv-dir ../data/sample_datasets]

All names, organisations and identifiers are fictional. CVE identifiers are synthetic.
"""
from __future__ import annotations

import argparse
import math
import random
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import create_engine, text

from secforce_shared.core.config import get_settings

SCHEMA = "secdata"

# ----------------------------------------------------------------------------- vocabularies
BUSINESS_UNITS = ["Retail Banking", "Corporate Banking", "Wealth Management", "Insurance", "Operations", "Technology"]
TEAMS = [
    ("Payments Engineering", "Retail Banking"), ("Digital Channels", "Retail Banking"), ("Card Platforms", "Retail Banking"),
    ("Lending Systems", "Corporate Banking"), ("Treasury Tech", "Corporate Banking"), ("Trade Finance IT", "Corporate Banking"),
    ("Advisor Platforms", "Wealth Management"), ("Portfolio Systems", "Wealth Management"),
    ("Claims Platform", "Insurance"), ("Policy Admin", "Insurance"),
    ("Core Operations IT", "Operations"), ("Data Platform", "Technology"), ("Identity Engineering", "Technology"),
    ("Infrastructure Services", "Technology"), ("Enterprise Apps", "Operations"),
]
FIRST = ["Avery", "Jordan", "Riley", "Morgan", "Casey", "Taylor", "Quinn", "Rowan", "Harper", "Emerson", "Sasha", "Devon",
         "Kai", "Noor", "Mira", "Tomas", "Ines", "Ravi", "Lena", "Omar", "Priya", "Elliot", "Nadia", "Felix", "Hana",
         "Jonah", "Leila", "Marco", "Tara", "Yusuf"]
LAST = ["Abbott", "Brennan", "Castillo", "Dimitrov", "Eklund", "Farrow", "Galloway", "Hartmann", "Ibarra", "Jansen",
        "Kowalski", "Lindqvist", "Moreau", "Nakamura", "Okafor", "Petrov", "Quintero", "Rahman", "Sorensen", "Thakur",
        "Uchida", "Valdez", "Whitlock", "Xu", "Yamada", "Zielinski"]
APP_PREFIX = ["Payments", "Claims", "Ledger", "Onboarding", "Advisor", "Treasury", "Card", "Loan", "Mortgage", "Policy",
              "Fraud", "Customer", "Trade", "Wealth", "Billing", "Identity", "Reporting", "Settlement", "Pricing", "Risk"]
APP_SUFFIX = ["Gateway", "Portal", "Engine", "Hub", "Service", "API", "Console", "Workbench", "Processor", "Tracker"]
SERVICE_NAMES = [
    "Online Banking", "Mobile Banking", "Card Payments", "Wire Transfers", "Customer Onboarding", "Loan Origination",
    "Mortgage Servicing", "Claims Processing", "Policy Administration", "Fraud Monitoring", "Treasury Operations",
    "Trade Settlement", "Wealth Advisory", "Customer Support", "Regulatory Reporting", "General Ledger", "Payroll",
    "Identity & Access", "Market Data", "Statement Generation", "ATM Network", "Merchant Acquiring", "KYC Screening",
    "Collections", "Pricing & Quotes", "Investor Portal", "Data Warehouse", "Email & Collaboration", "Document Management",
    "Customer Analytics", "Branch Operations", "Contact Centre", "Insurance Underwriting", "Reinsurance", "Cash Management",
    "FX Trading", "Securities Lending", "Custody Services", "Benefits Administration", "Procurement", "HR Systems",
    "Expense Management", "Vendor Payments", "Print & Mail", "Backup & Recovery", "Network Services", "Cloud Hosting",
    "Endpoint Management", "Security Monitoring", "Legal Case Management",
]
VULN_CATEGORIES = [
    ("Remote Code Execution", "critical"), ("SQL Injection", "high"), ("Deserialization", "critical"),
    ("Outdated TLS Library", "high"), ("Cross-Site Scripting", "medium"), ("Privilege Escalation", "high"),
    ("Insecure Default Configuration", "medium"), ("Information Disclosure", "low"), ("Missing Security Patch", "medium"),
    ("Weak Cipher Suite", "low"), ("Server-Side Request Forgery", "high"), ("Path Traversal", "medium"),
]
COMPONENTS = ["web-framework", "java-logging-lib", "openssl", "app-server", "xml-parser", "image-library", "jdbc-driver",
              "os-kernel", "ssh-daemon", "json-parser", "template-engine", "auth-module"]
SLA_DAYS = {"critical": 15, "high": 30, "medium": 90, "low": 180}
CRIT_LEVELS = ["critical", "high", "medium", "low"]

INCIDENT_CATEGORIES = ["Phishing", "Malware", "Unauthorized Access", "Credential Compromise", "Data Exfiltration",
                       "Policy Violation", "Brute Force", "Web Application Attack", "Insider Threat", "Lost Device"]
TACTICS = ["Initial Access", "Execution", "Persistence", "Privilege Escalation", "Defense Evasion", "Credential Access",
           "Discovery", "Lateral Movement", "Collection", "Exfiltration", "Command and Control", "Impact"]
RULE_THEMES = ["PowerShell", "Login", "DNS", "Process", "Registry", "Network", "Email", "Cloud API", "File", "Service"]
RULE_VERBS = ["Suspicious", "Anomalous", "Rare", "Excessive", "Unusual", "Unauthorised", "Encoded", "Outbound", "Failed", "New"]
ACTORS = ["Glass Heron", "Copper Wren", "Silent Orchard", "Basalt Fox", "Paper Lantern", "Iron Moth", "Velvet Tide",
          "Quartz Jackal", "Amber Sleet", "Hollow Pike", "Cinder Lark", "Mosaic Bear"]
VENDOR_A = ["Aurex", "Brightline", "Calder", "Delmont", "Everwell", "Fenwick", "Granite", "Halcyon", "Ivory", "Juniper",
            "Kestrel", "Lumen", "Meridian", "Nimbus", "Orchard", "Pinecrest", "Quillon", "Redwood", "Solace", "Tidewater",
            "Upland", "Vantage", "Westbrook", "Yarrow", "Zephyr", "Ashford", "Bramble", "Cobalt"]
VENDOR_B = ["Cloud Services", "Data Systems", "Payments", "Analytics", "Consulting", "Software", "Logistics", "Networks",
            "Security", "Hosting", "HR Solutions", "Print Services", "Telecom"]
INDUSTRIES = ["Cloud Hosting", "SaaS", "Payments Processing", "Professional Services", "Telecommunications", "Data Provider",
              "Facilities", "HR & Payroll", "Managed Security", "Logistics"]
CONTROLS = [
    ("Multi-factor Authentication", "Access Control"), ("Privileged Access Management", "Access Control"),
    ("Access Reviews", "Access Control"), ("Encryption at Rest", "Data Protection"), ("Encryption in Transit", "Data Protection"),
    ("Data Retention", "Data Protection"), ("Vulnerability Management", "Operations Security"), ("Patch Management", "Operations Security"),
    ("Logging & Monitoring", "Operations Security"), ("Incident Response", "Resilience"), ("Business Continuity", "Resilience"),
    ("Backup & Recovery", "Resilience"), ("Secure SDLC", "Application Security"), ("Penetration Testing", "Application Security"),
    ("Third-Party Subcontractor Oversight", "Governance"), ("Security Awareness Training", "Governance"),
    ("Security Policy", "Governance"), ("Network Segmentation", "Infrastructure"), ("Endpoint Protection", "Infrastructure"),
    ("Asset Inventory", "Infrastructure"),
]


@dataclass
class Ctx:
    seed: int
    as_of: date
    rng: random.Random = field(init=False)
    np: np.random.Generator = field(init=False)
    tables: dict[str, pd.DataFrame] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.rng = random.Random(self.seed)
        self.np = np.random.default_rng(self.seed)

    @property
    def now(self) -> datetime:
        return datetime.combine(self.as_of, time(0, 0), tzinfo=timezone.utc)

    def days_ago(self, d: float) -> datetime:
        return self.now - timedelta(days=d)


def person(rng: random.Random, i: int) -> str:
    return f"{FIRST[i % len(FIRST)]} {LAST[(i * 7 + rng.randint(0, 3)) % len(LAST)]}"


# ----------------------------------------------------------------------------- shared
def gen_shared(c: Ctx) -> None:
    r = c.rng
    teams = [dict(team_id=f"T{i+1:03d}", name=n, business_unit=bu, manager=person(r, i + 40)) for i, (n, bu) in enumerate(TEAMS)]
    c.tables["teams"] = pd.DataFrame(teams)
    services = []
    for i, name in enumerate(SERVICE_NAMES):
        crit = "critical" if i < 12 else ("high" if i < 26 else ("medium" if i < 40 else "low"))
        services.append(dict(service_id=f"BS{i+1:03d}", name=name, criticality=crit,
                             business_unit=BUSINESS_UNITS[i % len(BUSINESS_UNITS)],
                             description=f"{name} business service", rto_hours=[4, 8, 24, 72][CRIT_LEVELS.index(crit)]))
    c.tables["business_services"] = pd.DataFrame(services)


# ----------------------------------------------------------------------------- vulnerability management
def gen_vulnerability(c: Ctx) -> None:
    r, now = c.rng, c.now
    teams = c.tables["teams"]
    owners = []
    for i in range(100):
        t = teams.iloc[i % len(teams)]
        name = person(r, i)
        owners.append(dict(owner_id=f"OWN{i+1:03d}", name=name, email=f"{name.lower().replace(' ', '.')}{i+1}@example.com",
                           team_id=t.team_id, title=r.choice(["Application Owner", "Product Owner", "Engineering Lead", "Service Owner"])))
    owners_df = pd.DataFrame(owners)
    c.tables["app_owners"] = owners_df

    apps = []
    names = [f"{p} {s}" for p in APP_PREFIX for s in APP_SUFFIX]
    r.shuffle(names)
    crit_pool = ["critical"] * 15 + ["high"] * 25 + ["medium"] * 35 + ["low"] * 25
    r.shuffle(crit_pool)
    for i in range(100):
        o = owners_df.iloc[i]
        team = teams[teams.team_id == o.team_id].iloc[0]
        apps.append(dict(application_id=f"APP{i+1:03d}", name=names[i], owner_id=o.owner_id, team_id=o.team_id,
                         business_unit=team.business_unit, criticality=crit_pool[i],
                         environment="production", internet_facing=r.random() < 0.35,
                         data_classification=r.choice(["restricted", "confidential", "internal", "public"]),
                         created_at=c.days_ago(r.randint(400, 2500))))
    apps_df = pd.DataFrame(apps)

    # Pattern cohorts (deterministic picks)
    ids = list(apps_df.application_id)
    crit_ids = list(apps_df[apps_df.criticality == "critical"].application_id)
    growing = ids[3:9]                        # consistently growing backlogs
    poor = ids[12:18]                         # poor remediation rates
    aging_critical = crit_ids[:4]             # critical apps with aging findings
    overdue_teams = ["T004", "T009"]          # teams with unusually high overdue vulns
    c.tables["_cohorts"] = pd.DataFrame([{"cohort": k, "ids": ",".join(v)} for k, v in
                                         dict(growing=growing, poor=poor, aging_critical=aging_critical,
                                              overdue_teams=overdue_teams).items()])
    c.tables["applications"] = apps_df

    servers = []
    for i in range(300):
        env = "production" if i < 200 else r.choice(["staging", "development", "dr"])
        servers.append(dict(server_id=f"SRV{i+1:04d}", hostname=f"{env[:3]}-{r.choice(['app','db','web','mq'])}-{i+1:04d}",
                            os=r.choice(["RHEL 8", "RHEL 9", "Ubuntu 22.04", "Windows Server 2019", "Windows Server 2022"]),
                            environment=env, datacenter=r.choice(["DC-East", "DC-West", "Cloud-Region-1", "Cloud-Region-2"]),
                            criticality=r.choice(CRIT_LEVELS), ip_address=f"10.{i // 250}.{(i // 10) % 25}.{i % 250 + 1}"))
    c.tables["servers"] = pd.DataFrame(servers)

    # hosting: 2-4 servers per app; 5 hotspot servers host many apps, including vulnerable cohorts
    hotspots = ["SRV0007", "SRV0019", "SRV0042", "SRV0077", "SRV0101"]
    app_servers: set[tuple[str, str]] = set()
    for i, a in enumerate(ids):
        for s in r.sample(range(1, 201), r.randint(2, 4)):
            app_servers.add((a, f"SRV{s:04d}"))
    hot_apps = growing + poor + aging_critical
    for j, h in enumerate(hotspots):
        for a in hot_apps[j::2] + r.sample(ids, 4):
            app_servers.add((a, h))
    c.tables["application_servers"] = pd.DataFrame(sorted(app_servers), columns=["application_id", "server_id"])
    srv_by_app: dict[str, list[str]] = {}
    for a, s in sorted(app_servers):
        srv_by_app.setdefault(a, []).append(s)

    app_services = set()
    for i, a in enumerate(ids):
        app_services.add((a, f"BS{(i % 30) + 1:03d}"))
        if r.random() < 0.4:
            app_services.add((a, f"BS{r.randint(1, 30):03d}"))
    c.tables["application_services"] = pd.DataFrame(sorted(app_services), columns=["application_id", "service_id"])

    # CVE catalogue
    cves = []
    for i in range(160):
        cat, base_sev = VULN_CATEGORIES[i % len(VULN_CATEGORIES)]
        sev = base_sev if r.random() < 0.7 else r.choice(CRIT_LEVELS)
        cvss = {"critical": r.uniform(9.0, 10.0), "high": r.uniform(7.0, 8.9), "medium": r.uniform(4.0, 6.9), "low": r.uniform(0.5, 3.9)}[sev]
        comp = COMPONENTS[(i * 5) % len(COMPONENTS)]
        cves.append(dict(cve_id=f"CVE-{2023 + i % 3}-{90000 + i * 37}", title=f"{cat} in {comp}", category=cat,
                         component=comp, severity=sev, cvss=round(cvss, 1)))
    cve_df = pd.DataFrame(cves)
    widespread = list(cve_df.cve_id[:6])           # common vulnerability patterns
    emerging = list(cve_df[cve_df.severity.isin(["critical", "high"])].cve_id[-2:])  # emerging cluster in last 40 days

    vulns = []
    remediations = []
    vid = 0
    HISTORY = 365

    def add_vuln(app_row, detected: datetime, cve: dict, fix_factor: float, remediate_p: float, recurrence_of=None):
        nonlocal vid
        vid += 1
        sev = cve["severity"]
        sla = SLA_DAYS[sev]
        due = detected + timedelta(days=sla)
        remediated = None
        if r.random() < remediate_p:
            ttf = max(0.5, c.np.lognormal(math.log(sla * 0.55 * fix_factor), 0.55))
            cand = detected + timedelta(days=float(ttf))
            if cand < now:
                remediated = cand
        status = "remediated" if remediated else ("risk_accepted" if r.random() < 0.03 else "open")
        servers_for = srv_by_app.get(app_row.application_id) or ["SRV0001"]
        v = dict(vulnerability_id=f"VUL{vid:05d}", cve_id=cve["cve_id"], title=cve["title"], category=cve["category"],
                 component=cve["component"], severity=sev, cvss_score=cve["cvss"], application_id=app_row.application_id,
                 server_id=r.choice(servers_for), detected_at=detected, sla_due_at=due, remediated_at=remediated,
                 status=status, is_recurrence=recurrence_of is not None, recurrence_of=recurrence_of,
                 scanner=r.choice(["NetScan", "AppScan", "CloudScan"]))
        vulns.append(v)
        team = app_row.team_id
        if remediated or r.random() < 0.6:
            assigned = team if r.random() < 0.8 else r.choice(["T014", "T012", "T013"])  # infra / platform dependencies
            st = "completed" if remediated else r.choice(["in_progress", "in_progress", "blocked", "not_started"])
            remediations.append(dict(remediation_id=f"REM{len(remediations)+1:05d}", vulnerability_id=v["vulnerability_id"],
                                     assigned_team_id=assigned, action=r.choice(["Patch", "Upgrade component", "Config change", "Compensating control"]),
                                     ticket_id=f"CHG{100000 + len(remediations)}", status=st,
                                     opened_at=detected + timedelta(days=r.uniform(0.2, 5)),
                                     completed_at=remediated,
                                     blocked_reason=("Awaiting infrastructure maintenance window" if st == "blocked" else None)))
        return v

    cve_records = cves
    cve_by_id = {x["cve_id"]: x for x in cves}
    for _, app in apps_df.iterrows():
        a = app.application_id
        base = {"critical": 10, "high": 9, "medium": 8, "low": 6}[app.criticality]
        n = max(3, int(c.np.poisson(base)))
        fix_factor, rem_p = 1.0, 0.9
        if app.team_id in overdue_teams:
            fix_factor, rem_p = 2.6, 0.75
        if a in poor:
            rem_p, fix_factor = 0.25, 2.0
            n += 6
        for _ in range(n):
            d = r.uniform(0, HISTORY)
            cve = r.choice(cve_records[6:]) if r.random() > 0.25 else cve_by_id[r.choice(widespread)]
            add_vuln(app, c.days_ago(d), cve, fix_factor, rem_p)
        if a in growing:
            # inflow accelerating over the last 180 days, little remediation recently
            for k in range(14):
                d = 180 * (1 - math.sqrt((k + r.random()) / 14))  # denser near today
                cve = r.choice([x for x in cve_records if x["severity"] in ("critical", "high")])
                add_vuln(app, c.days_ago(max(1, d)), cve, 2.5, 0.35 if d < 90 else 0.7)
        if a in aging_critical:
            for _ in range(4):
                cve = r.choice([x for x in cve_records if x["severity"] == "critical"])
                add_vuln(app, c.days_ago(r.uniform(120, 260)), cve, 1.0, 0.0)
    # recurrence: same CVE re-detected on same app after remediation
    remediated_v = [v for v in vulns if v["remediated_at"] is not None and v["remediated_at"] < c.days_ago(30)]
    r.shuffle(remediated_v)
    for v in remediated_v[:45]:
        app = apps_df[apps_df.application_id == v["application_id"]].iloc[0]
        when = v["remediated_at"] + timedelta(days=r.uniform(15, 60))
        if when < now:
            cve = next(x for x in cve_records if x["cve_id"] == v["cve_id"])
            add_vuln(app, when, cve, 1.2, 0.6, recurrence_of=v["vulnerability_id"])
    # emerging cluster: two high/critical CVEs surfacing across many apps in the last 40 days
    for a in r.sample(ids, 22):
        app = apps_df[apps_df.application_id == a].iloc[0]
        cve = cve_by_id[r.choice(emerging)]
        add_vuln(app, c.days_ago(r.uniform(1, 40)), cve, 1.0, 0.3)

    c.tables["vulnerabilities"] = pd.DataFrame(vulns)
    c.tables["remediations"] = pd.DataFrame(remediations)

    findings = []
    for i in range(300):
        app = apps_df.iloc[r.randrange(100)]
        found = c.days_ago(r.uniform(0, 300))
        closed = found + timedelta(days=r.uniform(5, 120)) if r.random() < 0.65 else None
        if closed and closed > now:
            closed = None
        findings.append(dict(finding_id=f"SF{i+1:04d}", application_id=app.application_id,
                             source=r.choice(["SAST", "DAST", "Penetration Test", "Bug Bounty", "Cloud Posture"]),
                             severity=r.choice(CRIT_LEVELS), title=r.choice(VULN_CATEGORIES)[0], found_at=found,
                             closed_at=closed, status="closed" if closed else "open"))
    c.tables["security_findings"] = pd.DataFrame(findings)

    # Not mapped in the default ontology: available for onboarding (demo of extending the ontology).
    open_v = [v for v in vulns if v["status"] != "remediated"]
    exc = []
    for i, v in enumerate(r.sample(open_v, min(60, len(open_v)))):
        exc.append(dict(exception_id=f"EXC{i+1:04d}", vulnerability_id=v["vulnerability_id"], application_id=v["application_id"],
                        reason=r.choice(["Vendor fix not available", "Compensating control in place", "Legacy system decommission planned", "Business critical freeze"]),
                        approved_by=person(r, i + 60), approved_at=v["detected_at"] + timedelta(days=r.uniform(3, 20)),
                        expires_at=v["detected_at"] + timedelta(days=r.uniform(30, 200)),
                        status=r.choice(["approved", "approved", "expired", "pending"])))
    c.tables["risk_exceptions"] = pd.DataFrame(exc)


# ----------------------------------------------------------------------------- SOC
def gen_soc(c: Ctx) -> None:
    r, now = c.rng, c.now
    users = []
    for i in range(300):
        name = person(r, i + 100)
        users.append(dict(user_id=f"USR{i+1:04d}", username=f"{name.split()[0][0].lower()}{name.split()[1].lower()}{i+1}",
                          display_name=name, department=r.choice(["Finance", "Engineering", "Operations", "Sales", "HR", "Legal", "IT"]),
                          business_unit=r.choice(BUSINESS_UNITS), privileged=r.random() < 0.12))
    users_df = pd.DataFrame(users)
    c.tables["users"] = users_df

    servers = c.tables["servers"]
    assets = []
    for i in range(400):
        if i < 200:
            s = servers.iloc[i]
            assets.append(dict(asset_id=f"AST{i+1:04d}", hostname=s.hostname, asset_type="server", server_id=s.server_id,
                               business_unit=r.choice(BUSINESS_UNITS), criticality=s.criticality, owner_user_id=None))
        else:
            assets.append(dict(asset_id=f"AST{i+1:04d}", hostname=f"wks-{i+1:04d}", asset_type=r.choice(["workstation", "laptop", "laptop", "cloud-instance", "network-device"]),
                               server_id=None, business_unit=r.choice(BUSINESS_UNITS), criticality=r.choice(["medium", "low", "low", "high"]),
                               owner_user_id=f"USR{r.randint(1, 300):04d}"))
    assets_df = pd.DataFrame(assets)
    # hotspot VM servers -> SOC asset cluster (cross-domain signal)
    hotspot_assets = list(assets_df[assets_df.server_id.isin(["SRV0007", "SRV0019", "SRV0042", "SRV0077", "SRV0101"])].asset_id)
    c.tables["assets"] = assets_df

    rules = []
    for i in range(100):
        theme = RULE_THEMES[i % len(RULE_THEMES)]
        verb = RULE_VERBS[(i * 3) % len(RULE_VERBS)]
        rules.append(dict(rule_id=f"DR{i+1:03d}", name=f"{verb} {theme} Activity #{i+1}", source=r.choice(["SIEM", "EDR", "NDR", "Email Gateway", "Cloud"]),
                          tactic=TACTICS[i % len(TACTICS)], mitre_technique=f"T{1000 + (i * 17) % 600}",
                          severity=r.choice(CRIT_LEVELS), enabled=True, created_at=c.days_ago(r.randint(200, 900)),
                          owner_team="Detection Engineering"))
    rules[16].update(name="Encoded PowerShell Command Execution", severity="high", source="EDR", tactic="Execution", mitre_technique="T1059")
    rules[42].update(name="Impossible Travel Login", severity="medium", source="SIEM", tactic="Initial Access", mitre_technique="T1078")
    rules[7].update(name="Credential Phishing Link Clicked", severity="high", source="Email Gateway", tactic="Initial Access", mitre_technique="T1566")
    c.tables["detection_rules"] = pd.DataFrame(rules)
    noisy = {"DR017": 0.9, "DR043": 0.72}

    actors = [dict(actor_id=f"TA{i+1:02d}", name=n, motivation=r.choice(["Financial", "Espionage", "Hacktivism"]),
                   sophistication=r.choice(["low", "medium", "high"]), first_observed=c.days_ago(r.randint(200, 900)))
              for i, n in enumerate(ACTORS)]
    c.tables["threat_actors"] = pd.DataFrame(actors)
    iocs = []
    for i in range(200):
        t = r.choice(["ip", "domain", "file_hash", "url", "email"])
        val = {"ip": f"203.0.113.{i % 254 + 1}", "domain": f"login-update-{i}.example.net", "file_hash": f"{r.getrandbits(128):032x}",
               "url": f"https://cdn-{i}.example.org/a", "email": f"billing{i}@example.org"}[t]
        iocs.append(dict(ioc_id=f"IOC{i+1:04d}", ioc_type=t, value=val, actor_id=f"TA{(i % 12) + 1:02d}",
                         confidence=r.choice(["low", "medium", "high"]), first_seen=c.days_ago(r.uniform(0, 200))))
    c.tables["iocs"] = pd.DataFrame(iocs)

    HIST = 180
    incidents, inc_assets, alerts = [], [], []
    sev_w_base = [0.06, 0.2, 0.44, 0.3]
    for i in range(1000):
        # more incidents in recent weeks: inverse-CDF on a mildly increasing density
        u = r.random()
        age = HIST * (1 - u ** 0.8)
        occurred = c.days_ago(age) + timedelta(minutes=r.randint(0, 1439))
        recent = age < 45
        sev_w = [0.16, 0.34, 0.32, 0.18] if recent else sev_w_base
        severity = r.choices(CRIT_LEVELS, weights=sev_w)[0]
        cat = r.choices(INCIDENT_CATEGORIES, weights=[16, 12, 10 if not recent else 18, 8 if not recent else 15, 5, 12, 9, 8, 4, 6])[0]
        bu = r.choice(BUSINESS_UNITS)
        actor = None
        if r.random() < 0.18:
            actor = f"TA{r.randint(2, 12):02d}"
        asset = r.choice(hotspot_assets) if r.random() < 0.1 else f"AST{r.randint(1, 400):04d}"
        mttd_h = float(c.np.lognormal(math.log(6), 0.8))
        slowdown = 1.0 + (max(0.0, 60 - age) / 60) * 1.4  # response slows in last 60 days
        mttr_h = float(c.np.lognormal(math.log(4 * slowdown), 0.6))
        res_h = float(c.np.lognormal(math.log({"critical": 36, "high": 48, "medium": 72, "low": 96}[severity] * slowdown), 0.5))
        detected = occurred + timedelta(hours=mttd_h)
        responded = detected + timedelta(hours=mttr_h)
        resolved = responded + timedelta(hours=res_h)
        if resolved > now:
            resolved = None
        if responded > now:
            responded = None
        escalated = severity in ("critical", "high") and r.random() < (0.55 if recent else 0.35)
        incidents.append(dict(incident_id=f"INC{i+1:05d}", title=f"{cat} - {bu}", category=cat, severity=severity,
                              business_unit=bu, primary_asset_id=asset, actor_id=actor, occurred_at=occurred,
                              detected_at=detected, responded_at=responded, resolved_at=resolved,
                              status="closed" if resolved else ("investigating" if responded else "new"),
                              escalated=escalated, escalation_level=(r.randint(1, 3) if escalated else 0),
                              analyst=person(r, r.randint(0, 30))))
    # recurring attack pattern: Glass Heron credential phishing campaign every ~9 days across 3 BUs
    k = len(incidents)
    for j, day in enumerate(range(170, 0, -9)):
        for bu in ["Retail Banking", "Wealth Management", "Insurance"][: 1 + j % 3]:
            k += 1
            occurred = c.days_ago(day + r.random())
            detected = occurred + timedelta(hours=r.uniform(1, 10))
            responded = detected + timedelta(hours=r.uniform(1, 8))
            resolved = responded + timedelta(hours=r.uniform(20, 80))
            incidents.append(dict(incident_id=f"INC{k:05d}", title=f"Credential phishing campaign - {bu}", category="Credential Compromise",
                                  severity="high", business_unit=bu, primary_asset_id=f"AST{r.randint(201, 400):04d}", actor_id="TA01",
                                  occurred_at=occurred, detected_at=detected, responded_at=responded,
                                  resolved_at=resolved if resolved < now else None, status="closed" if resolved < now else "investigating",
                                  escalated=True, escalation_level=2, analyst=person(r, r.randint(0, 30))))
    incidents = incidents[:1000] if len(incidents) > 1060 else incidents
    inc_df = pd.DataFrame(incidents)
    c.tables["security_incidents"] = inc_df
    for inc in incidents:
        inc_assets.append((inc["incident_id"], inc["primary_asset_id"], "primary"))
        for _ in range(r.choice([0, 0, 1, 2])):
            inc_assets.append((inc["incident_id"], f"AST{r.randint(1, 400):04d}", "secondary"))
    c.tables["incident_assets"] = pd.DataFrame(sorted(set(inc_assets)), columns=["incident_id", "asset_id", "role"]).drop_duplicates(["incident_id", "asset_id"])

    # alerts: linked to incidents first
    aid = 0
    for inc in incidents:
        for _ in range(r.randint(1, 3)):
            aid += 1
            rule = "DR008" if inc["actor_id"] == "TA01" else f"DR{r.randint(1, 100):03d}"
            alerts.append(dict(alert_id=f"ALR{aid:05d}", rule_id=rule, asset_id=inc["primary_asset_id"],
                               user_id=f"USR{r.randint(1, 300):04d}", created_at=inc["detected_at"] - timedelta(minutes=r.randint(1, 120)),
                               severity=inc["severity"], is_false_positive=False, disposition="true_positive",
                               incident_id=inc["incident_id"], ioc_id=(f"IOC{r.randint(1, 200):04d}" if r.random() < 0.3 else None)))
    while aid < 5000:
        aid += 1
        u = r.random()
        if u < 0.2:
            rule = "DR017"
            age = HIST * (1 - r.random() ** 0.6)  # increasing volume
        elif u < 0.27:
            rule = "DR043"
            age = r.uniform(0, HIST)
        else:
            rule = f"DR{r.randint(1, 100):03d}"
            age = r.uniform(0, HIST)
        fp_p = noisy.get(rule, 0.35)
        fp = r.random() < fp_p
        alerts.append(dict(alert_id=f"ALR{aid:05d}", rule_id=rule, asset_id=f"AST{r.randint(1, 400):04d}", user_id=f"USR{r.randint(1, 300):04d}",
                           created_at=c.days_ago(age), severity=r.choice(CRIT_LEVELS[1:]), is_false_positive=fp,
                           disposition="false_positive" if fp else r.choice(["benign", "true_positive", "pending"]),
                           incident_id=None, ioc_id=None))
    c.tables["security_alerts"] = pd.DataFrame(alerts)

    events = []
    for i in range(3000):
        events.append(dict(event_id=f"EVT{i+1:05d}", asset_id=(r.choice(hotspot_assets) if r.random() < 0.08 else f"AST{r.randint(1, 400):04d}"),
                           user_id=f"USR{r.randint(1, 300):04d}", event_type=r.choice(["login", "process_start", "network_connection", "file_write", "dns_query"]),
                           event_time=c.days_ago(r.uniform(0, HIST)), ioc_id=(f"IOC{r.randint(1, 200):04d}" if r.random() < 0.15 else None),
                           source=r.choice(["EDR", "Firewall", "Proxy", "IdP"])))
    c.tables["security_events"] = pd.DataFrame(events)


# ----------------------------------------------------------------------------- third-party risk
def gen_tprm(c: Ctx) -> None:
    r, now = c.rng, c.now
    parents = []
    for i in range(140):
        parents.append(dict(company_id=f"VC{i+1:03d}", legal_name=f"{VENDOR_A[i % len(VENDOR_A)]} {['Holdings', 'Group', 'Corp', 'Ltd', 'Partners'][i % 5]} {i // len(VENDOR_A) + 1}",
                            country=r.choice(["United States", "United Kingdom", "Germany", "India", "Ireland", "Canada", "Singapore"]),
                            ownership=r.choice(["public", "private", "private", "pe-backed"])))
    c.tables["vendor_companies"] = pd.DataFrame(parents)

    crit_pool = ["critical"] * 25 + ["high"] * 50 + ["medium"] * 75 + ["low"] * 50
    r.shuffle(crit_pool)
    vendors = []
    for i in range(200):
        vendors.append(dict(vendor_id=f"VND{i+1:03d}", name=f"{VENDOR_A[(i * 3) % len(VENDOR_A)]} {VENDOR_B[i % len(VENDOR_B)]}" + (f" {i // 40 + 1}" if i >= 40 else ""),
                            company_id=f"VC{(i % 140) + 1:03d}", industry=r.choice(INDUSTRIES), criticality=crit_pool[i],
                            tier=CRIT_LEVELS.index(crit_pool[i]) + 1, data_access=r.choice(["none", "internal", "confidential", "restricted"]),
                            relationship_owner=person(r, i + 200), onboarded_at=c.days_ago(r.randint(500, 2500)),
                            current_risk_score=0.0, risk_rating="", status="active"))
    vdf = pd.DataFrame(vendors)
    vids = list(vdf.vendor_id)
    crit_vendor_ids = list(vdf[vdf.criticality.isin(["critical", "high"])].vendor_id)
    deteriorating = crit_vendor_ids[:9] + vids[150:155]
    repeat_deficient = vids[20:35]
    overdue_vendors = crit_vendor_ids[10:18] + vids[100:104]

    # monthly risk history (18 months)
    hist = []
    final_scores = {}
    for v in vids:
        base = r.uniform(25, 60)
        slope = r.uniform(-0.4, 0.4)
        if v in deteriorating:
            slope = r.uniform(1.6, 3.0)
            base = r.uniform(35, 50)
        for m in range(18, -1, -1):
            d = (c.as_of.replace(day=1) - pd.DateOffset(months=m)).date()
            t = 18 - m
            score = base + slope * t + r.gauss(0, 2.0)
            score = min(98, max(5, score))
            hist.append(dict(vendor_id=v, snapshot_date=d, risk_score=round(score, 1)))
            final_scores[v] = round(score, 1)
    c.tables["vendor_risk_history"] = pd.DataFrame(hist)
    vdf["current_risk_score"] = vdf.vendor_id.map(final_scores)
    vdf["risk_rating"] = pd.cut(vdf.current_risk_score, [0, 35, 55, 75, 100], labels=["low", "medium", "high", "critical"]).astype(str)
    c.tables["vendors"] = vdf

    contracts = []
    for i, v in enumerate(vids):
        for j in range(r.choice([1, 1, 2])):
            start = c.days_ago(r.randint(100, 1500))
            contracts.append(dict(contract_id=f"CTR{len(contracts)+1:04d}", vendor_id=v, start_date=start.date(),
                                  end_date=(start + timedelta(days=r.choice([365, 730, 1095]))).date(),
                                  annual_value=round(r.uniform(20, 2500) * 1000, -3), has_security_clause=r.random() < 0.85,
                                  has_right_to_audit=r.random() < 0.7, data_access_level=vdf.iloc[i].data_access))
    c.tables["contracts"] = pd.DataFrame(contracts)

    vs = set()
    services = c.tables["business_services"]
    crit_services = list(services[services.criticality == "critical"].service_id)
    for i, v in enumerate(vids):
        for _ in range(r.randint(1, 3)):
            vs.add((v, f"BS{r.randint(1, 50):03d}"))
    for k, v in enumerate(deteriorating):
        vs.add((v, crit_services[k % len(crit_services)]))
    vs_df = pd.DataFrame(sorted(vs), columns=["vendor_id", "service_id"])
    vs_df["dependency_level"] = [r.choice(["primary", "secondary", "supporting"]) for _ in range(len(vs_df))]
    c.tables["vendor_services"] = vs_df

    controls = [dict(control_id=f"SC{i+1:02d}", name=n, control_domain=d, framework="Internal Control Framework v3")
                for i, (n, d) in enumerate(CONTROLS)]
    c.tables["security_controls"] = pd.DataFrame(controls)

    assessments, findings, actions = [], [], []
    # 500 assessments: 2-3 per vendor across ~30 months
    per_vendor = {v: 2 for v in vids}
    for v in r.sample(vids, 100):
        per_vendor[v] = 3
    aidx = 0
    for v in vids:
        n = per_vendor[v]
        hist_v = c.tables["vendor_risk_history"]
        for k in range(n):
            aidx += 1
            started = c.days_ago(900 - k * 330 - r.uniform(0, 120)) if n == 3 else c.days_ago(700 - k * 420 - r.uniform(0, 150))
            if started > c.days_ago(20):
                started = c.days_ago(r.uniform(20, 60))
            due = started + timedelta(days=45)
            recent_q = started > c.days_ago(200)
            late_p = 0.45 if recent_q else 0.2
            completed = started + timedelta(days=r.uniform(20, 44) if r.random() > late_p else r.uniform(50, 110))
            status = "completed"
            if completed > now:
                completed = None
                status = "overdue" if due < now else "in_progress"
            score_base = float(hist_v[hist_v.vendor_id == v].risk_score.iloc[min(18, max(0, 18 - int((now - started).days / 30)))])
            assessments.append(dict(assessment_id=f"ASM{aidx:04d}", vendor_id=v, assessment_type=("Initial Due Diligence" if k == 0 else r.choice(["Annual Review", "Annual Review", "Targeted Review", "Onsite Review"])),
                                    started_at=started, due_at=due, completed_at=completed, status=status,
                                    risk_score=round(score_base + r.gauss(0, 3), 1), assessor=person(r, aidx % 25 + 300),
                                    sequence=k + 1))
    adf = pd.DataFrame(assessments)
    c.tables["assessments"] = adf

    fid = 0
    for _, a in adf.iterrows():
        v = a.vendor_id
        nf = 2
        if v in deteriorating:
            nf = 2 + int(a.sequence)
        if v in repeat_deficient:
            nf = 3
        for j in range(nf):
            if fid >= 1000:
                break
            fid += 1
            if v in repeat_deficient and j == 0:
                ctrl = f"SC{(vids.index(v) % 5) + 1:02d}"  # same control fails every assessment
            else:
                ctrl = f"SC{r.randint(1, 20):02d}"
            sev = r.choices(CRIT_LEVELS, weights=[0.12, 0.28, 0.4, 0.2] if v not in deteriorating else [0.3, 0.4, 0.2, 0.1])[0]
            identified = a.started_at + timedelta(days=r.uniform(5, 30))
            if identified > now:
                identified = now - timedelta(days=1)
            due = identified + timedelta(days={"critical": 30, "high": 60, "medium": 120, "low": 180}[sev])
            resolve_p = 0.2 if v in overdue_vendors else 0.75
            resolved = identified + timedelta(days=r.uniform(10, 200)) if r.random() < resolve_p else None
            if resolved and resolved > now:
                resolved = None
            status = "resolved" if resolved else ("overdue" if due < now else "open")
            findings.append(dict(finding_id=f"VF{fid:05d}", assessment_id=a.assessment_id, vendor_id=v, control_id=ctrl,
                                 severity=sev, title=f"{CONTROLS[int(ctrl[2:]) - 1][0]} deficiency", identified_at=identified,
                                 due_at=due, resolved_at=resolved, status=status))
            act_due = identified + timedelta(days=r.uniform(20, 90))
            act_done = resolved if resolved else None
            actions.append(dict(action_id=f"RA{fid:05d}", finding_id=f"VF{fid:05d}", vendor_id=v,
                                description=f"Remediate {CONTROLS[int(ctrl[2:]) - 1][0].lower()} gap",
                                owner=f"{vdf[vdf.vendor_id == v].iloc[0].name} security team", due_at=act_due, completed_at=act_done,
                                status="completed" if act_done else ("overdue" if act_due < now else "open")))
    # pad to exactly 1000 findings on random vendors if needed
    while fid < 1000:
        a = adf.iloc[r.randrange(len(adf))]
        fid += 1
        ctrl = f"SC{r.randint(1, 20):02d}"
        sev = r.choice(CRIT_LEVELS)
        identified = min(a.started_at + timedelta(days=r.uniform(5, 30)), now - timedelta(days=1))
        due = identified + timedelta(days=90)
        resolved = identified + timedelta(days=r.uniform(10, 150)) if r.random() < 0.7 else None
        if resolved and resolved > now:
            resolved = None
        findings.append(dict(finding_id=f"VF{fid:05d}", assessment_id=a.assessment_id, vendor_id=a.vendor_id, control_id=ctrl, severity=sev,
                             title=f"{CONTROLS[int(ctrl[2:]) - 1][0]} deficiency", identified_at=identified, due_at=due, resolved_at=resolved,
                             status="resolved" if resolved else ("overdue" if due < now else "open")))
        actions.append(dict(action_id=f"RA{fid:05d}", finding_id=f"VF{fid:05d}", vendor_id=a.vendor_id, description="Remediate control gap",
                            owner="Vendor security team", due_at=identified + timedelta(days=60), completed_at=resolved,
                            status="completed" if resolved else ("overdue" if identified + timedelta(days=60) < now else "open")))
    c.tables["vendor_findings"] = pd.DataFrame(findings)
    c.tables["remediation_actions"] = pd.DataFrame(actions)


# ----------------------------------------------------------------------------- DDL + load
DDL = f"""
DROP SCHEMA IF EXISTS {SCHEMA} CASCADE;
CREATE SCHEMA {SCHEMA};
CREATE TABLE {SCHEMA}.dataset_meta (as_of date, seed int, generated_at timestamptz, notes text);
CREATE TABLE {SCHEMA}.teams (team_id text PRIMARY KEY, name text, business_unit text, manager text);
CREATE TABLE {SCHEMA}.business_services (service_id text PRIMARY KEY, name text, criticality text, business_unit text, description text, rto_hours int);
CREATE TABLE {SCHEMA}.app_owners (owner_id text PRIMARY KEY, name text, email text, team_id text REFERENCES {SCHEMA}.teams, title text);
CREATE TABLE {SCHEMA}.applications (application_id text PRIMARY KEY, name text, owner_id text REFERENCES {SCHEMA}.app_owners, team_id text REFERENCES {SCHEMA}.teams,
  business_unit text, criticality text, environment text, internet_facing boolean, data_classification text, created_at timestamptz);
CREATE TABLE {SCHEMA}.servers (server_id text PRIMARY KEY, hostname text, os text, environment text, datacenter text, criticality text, ip_address text);
CREATE TABLE {SCHEMA}.application_servers (application_id text REFERENCES {SCHEMA}.applications, server_id text REFERENCES {SCHEMA}.servers, PRIMARY KEY (application_id, server_id));
CREATE TABLE {SCHEMA}.application_services (application_id text REFERENCES {SCHEMA}.applications, service_id text REFERENCES {SCHEMA}.business_services, PRIMARY KEY (application_id, service_id));
CREATE TABLE {SCHEMA}.vulnerabilities (vulnerability_id text PRIMARY KEY, cve_id text, title text, category text, component text, severity text, cvss_score numeric(3,1),
  application_id text REFERENCES {SCHEMA}.applications, server_id text REFERENCES {SCHEMA}.servers, detected_at timestamptz, sla_due_at timestamptz,
  remediated_at timestamptz, status text, is_recurrence boolean, recurrence_of text, scanner text);
CREATE TABLE {SCHEMA}.remediations (remediation_id text PRIMARY KEY, vulnerability_id text REFERENCES {SCHEMA}.vulnerabilities, assigned_team_id text REFERENCES {SCHEMA}.teams,
  action text, ticket_id text, status text, opened_at timestamptz, completed_at timestamptz, blocked_reason text);
CREATE TABLE {SCHEMA}.security_findings (finding_id text PRIMARY KEY, application_id text REFERENCES {SCHEMA}.applications, source text, severity text, title text,
  found_at timestamptz, closed_at timestamptz, status text);
CREATE TABLE {SCHEMA}.risk_exceptions (exception_id text PRIMARY KEY, vulnerability_id text REFERENCES {SCHEMA}.vulnerabilities, application_id text, reason text,
  approved_by text, approved_at timestamptz, expires_at timestamptz, status text);
CREATE TABLE {SCHEMA}.users (user_id text PRIMARY KEY, username text, display_name text, department text, business_unit text, privileged boolean);
CREATE TABLE {SCHEMA}.assets (asset_id text PRIMARY KEY, hostname text, asset_type text, server_id text REFERENCES {SCHEMA}.servers, business_unit text, criticality text, owner_user_id text);
CREATE TABLE {SCHEMA}.detection_rules (rule_id text PRIMARY KEY, name text, source text, tactic text, mitre_technique text, severity text, enabled boolean, created_at timestamptz, owner_team text);
CREATE TABLE {SCHEMA}.threat_actors (actor_id text PRIMARY KEY, name text, motivation text, sophistication text, first_observed timestamptz);
CREATE TABLE {SCHEMA}.iocs (ioc_id text PRIMARY KEY, ioc_type text, value text, actor_id text REFERENCES {SCHEMA}.threat_actors, confidence text, first_seen timestamptz);
CREATE TABLE {SCHEMA}.security_incidents (incident_id text PRIMARY KEY, title text, category text, severity text, business_unit text, primary_asset_id text REFERENCES {SCHEMA}.assets,
  actor_id text REFERENCES {SCHEMA}.threat_actors, occurred_at timestamptz, detected_at timestamptz, responded_at timestamptz, resolved_at timestamptz, status text,
  escalated boolean, escalation_level int, analyst text);
CREATE TABLE {SCHEMA}.incident_assets (incident_id text REFERENCES {SCHEMA}.security_incidents, asset_id text REFERENCES {SCHEMA}.assets, role text, PRIMARY KEY (incident_id, asset_id));
CREATE TABLE {SCHEMA}.security_alerts (alert_id text PRIMARY KEY, rule_id text REFERENCES {SCHEMA}.detection_rules, asset_id text REFERENCES {SCHEMA}.assets, user_id text,
  created_at timestamptz, severity text, is_false_positive boolean, disposition text, incident_id text REFERENCES {SCHEMA}.security_incidents, ioc_id text);
CREATE TABLE {SCHEMA}.security_events (event_id text PRIMARY KEY, asset_id text REFERENCES {SCHEMA}.assets, user_id text, event_type text, event_time timestamptz, ioc_id text, source text);
CREATE TABLE {SCHEMA}.vendor_companies (company_id text PRIMARY KEY, legal_name text, country text, ownership text);
CREATE TABLE {SCHEMA}.vendors (vendor_id text PRIMARY KEY, name text, company_id text REFERENCES {SCHEMA}.vendor_companies, industry text, criticality text, tier int,
  data_access text, relationship_owner text, onboarded_at timestamptz, current_risk_score numeric(5,1), risk_rating text, status text);
CREATE TABLE {SCHEMA}.vendor_risk_history (vendor_id text REFERENCES {SCHEMA}.vendors, snapshot_date date, risk_score numeric(5,1), PRIMARY KEY (vendor_id, snapshot_date));
CREATE TABLE {SCHEMA}.contracts (contract_id text PRIMARY KEY, vendor_id text REFERENCES {SCHEMA}.vendors, start_date date, end_date date, annual_value numeric(14,2),
  has_security_clause boolean, has_right_to_audit boolean, data_access_level text);
CREATE TABLE {SCHEMA}.vendor_services (vendor_id text REFERENCES {SCHEMA}.vendors, service_id text REFERENCES {SCHEMA}.business_services, dependency_level text, PRIMARY KEY (vendor_id, service_id));
CREATE TABLE {SCHEMA}.security_controls (control_id text PRIMARY KEY, name text, control_domain text, framework text);
CREATE TABLE {SCHEMA}.assessments (assessment_id text PRIMARY KEY, vendor_id text REFERENCES {SCHEMA}.vendors, assessment_type text, started_at timestamptz, due_at timestamptz,
  completed_at timestamptz, status text, risk_score numeric(5,1), assessor text, sequence int);
CREATE TABLE {SCHEMA}.vendor_findings (finding_id text PRIMARY KEY, assessment_id text REFERENCES {SCHEMA}.assessments, vendor_id text REFERENCES {SCHEMA}.vendors,
  control_id text REFERENCES {SCHEMA}.security_controls, severity text, title text, identified_at timestamptz, due_at timestamptz, resolved_at timestamptz, status text);
CREATE TABLE {SCHEMA}.remediation_actions (action_id text PRIMARY KEY, finding_id text REFERENCES {SCHEMA}.vendor_findings, vendor_id text REFERENCES {SCHEMA}.vendors,
  description text, owner text, due_at timestamptz, completed_at timestamptz, status text);
"""

LOAD_ORDER = ["teams", "business_services", "app_owners", "applications", "servers", "application_servers", "application_services",
              "vulnerabilities", "remediations", "security_findings", "risk_exceptions", "users", "assets", "detection_rules", "threat_actors",
              "iocs", "security_incidents", "incident_assets", "security_alerts", "security_events", "vendor_companies", "vendors",
              "vendor_risk_history", "contracts", "vendor_services", "security_controls", "assessments", "vendor_findings", "remediation_actions"]

INDEXES = [
    "CREATE INDEX ON {s}.vulnerabilities (application_id)", "CREATE INDEX ON {s}.vulnerabilities (detected_at)",
    "CREATE INDEX ON {s}.security_alerts (rule_id)", "CREATE INDEX ON {s}.security_alerts (created_at)",
    "CREATE INDEX ON {s}.security_incidents (occurred_at)", "CREATE INDEX ON {s}.vendor_findings (vendor_id)",
    "CREATE INDEX ON {s}.assessments (vendor_id)",
]


def generate(seed: int = 42, as_of: date | None = None) -> Ctx:
    c = Ctx(seed=seed, as_of=as_of or date.today())
    gen_shared(c)
    gen_vulnerability(c)
    gen_soc(c)
    gen_tprm(c)
    return c


def load(c: Ctx, database_url: str, csv_dir: Path | None = None, reader_role: str | None = "secforce_reader") -> dict[str, int]:
    engine = create_engine(database_url)
    with engine.begin() as conn:
        for stmt in DDL.split(";\n"):
            if stmt.strip():
                conn.execute(text(stmt))
        conn.execute(text(f"INSERT INTO {SCHEMA}.dataset_meta VALUES (:a, :s, now(), :n)"),
                     dict(a=c.as_of, s=c.seed, n="Synthetic data generated by SecForce. All names and identifiers are fictional."))
    counts = {}
    for name in LOAD_ORDER:
        df = c.tables[name]
        df.to_sql(name, engine, schema=SCHEMA, if_exists="append", index=False, method="multi", chunksize=1000)
        counts[name] = len(df)
        if csv_dir:
            csv_dir.mkdir(parents=True, exist_ok=True)
            df.to_csv(csv_dir / f"{name}.csv", index=False)
    with engine.begin() as conn:
        for ix in INDEXES:
            conn.execute(text(ix.format(s=SCHEMA)))
        conn.execute(text(f"ANALYZE"))
        if reader_role:
            exists = conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), dict(r=reader_role)).scalar()
            if exists:
                conn.execute(text(f"GRANT USAGE ON SCHEMA {SCHEMA} TO {reader_role}"))
                conn.execute(text(f"GRANT SELECT ON ALL TABLES IN SCHEMA {SCHEMA} TO {reader_role}"))
    engine.dispose()
    return counts


def main() -> None:
    ap = argparse.ArgumentParser(description="Generate SecForce synthetic InfoSec datasets")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--as-of", type=lambda s: date.fromisoformat(s), default=None, help="Anchor date (default: today)")
    ap.add_argument("--csv-dir", type=Path, default=None, help="Also export CSV files to this directory")
    ap.add_argument("--database-url", default=None)
    args = ap.parse_args()
    c = generate(args.seed, args.as_of)
    counts = load(c, args.database_url or get_settings().database_url, args.csv_dir)
    print(f"Generated sample data as of {c.as_of} (seed={c.seed}):")
    for k, v in counts.items():
        print(f"  {SCHEMA}.{k:<22} {v:>6}")


if __name__ == "__main__":
    main()
