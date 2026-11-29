# Synthetic CI fixtures

Every record here is **invented test data**. Titles are tagged `[FIXTURE]`; prices, quotes
and announcements are fictional even though the vendor domains are real (classification
depends on the domain). Do not publish or present briefs generated from these files as
market intelligence. Real briefs come from the live connectors.

Each record has a `_role` used by `tests/test_ci_missions.py` to assert behaviour:
first-party pricing/announcement pages (primary), a duplicate URL with tracking params,
a syndicated copy (near-duplicate), a vendor comparison page (must not count as primary),
an HTML-laden title, an off-topic result (must be dropped), plus aggregator, community,
and high-trust-secondary items. Use one offline with:

    $env:AGGRO_FIXTURE_CORPUS="tests/fixtures/ci/mural-vs-miro.json"
    python -m research_os run --mission missions/mural-vs-miro.yaml --connector fixture --db $env:TEMP\x.sqlite
