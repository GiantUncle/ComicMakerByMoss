"""The single validation core.

Rules live here, one place per domain. Stage runners, the episode checker and
the UI all read the same issue shape (`.issues`); a page that passes selection
must pass the same predicate after the fact.
"""
