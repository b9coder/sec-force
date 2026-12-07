"""External threat intelligence (CISA KEV, FIRST EPSS, NVD applicability) used to enrich vulnerability signals.

* `feeds`: read the feeds live or from the committed snapshot.
* `ingest`: load them into `secdata` and map each inventory CVE to its installed product and version.
* `assess`: how KEV and EPSS change priority, and how to describe them. The one place these rules live.
"""
