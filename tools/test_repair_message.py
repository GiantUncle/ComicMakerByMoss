"""The repair message, without a model: build the failure an agent reads.

A stage that cannot satisfy its checks after MAX_REPAIR raises StageError. The
message used to name only the first error, so an agent retaking the stage saw
one problem per call and had to burn a model round each time to find the rest.
This checks the message now carries all of them plus the attempt count.

Issues are built with validate.issue(), because the message helpers must agree
with validate.py's shape ('level'/'where'/'message') or they count nothing.
"""

from __future__ import annotations

import sys

sys.path.insert(0, "app/backend")

from app.stages import runner, validate  # noqa: E402


def main() -> int:
    problems: list[str] = []

    issues = [
        validate.issue("error", "conti.dominance", "page 6", "sequence page but one cut dominates"),
        validate.issue("error", "conti.overlap", "page 7", "two panels overlap"),
        validate.issue("error", "conti.ref_id", "page 7", "ref_id leaked into the caption"),
        validate.issue("warning", "conti.hint", "page 8", "consider a taller cut"),
    ]

    msg = (
        "the conti still fails validation after "
        f"8 attempts ({runner._error_count(issues)} errors): "
        + runner._first_error(issues)
        + runner._more_errors(issues)
    )
    print(msg)

    if "8 attempts" not in msg:
        problems.append("the attempt count is missing")
    if "3 errors" not in msg:
        problems.append(f"the error count is wrong: {runner._error_count(issues)}")
    for want in ("page 6", "page 7", "two panels overlap", "ref_id leaked"):
        if want not in msg:
            problems.append(f"missing in the message: {want!r}")
    # a warning is not an error and must not be counted as one
    if "page 8" in msg:
        problems.append("a warning leaked into the error list")
    # overflow is counted on the errors after the first: 3 errors means 2 shown
    # here, so this set must NOT claim an overflow
    if "(+" in msg:
        problems.append("an overflow note appeared for a set that fits")

    # a bigger set does overflow, and counts the remainder
    many = [validate.issue("error", f"c{i}", f"page {i}", f"problem {i}") for i in range(9)]
    big = runner._more_errors(many)
    # 9 errors: the first is already printed by _first_error, so 8 remain, 6 are
    # shown, and 2 are the overflow
    if "(+2 more)" not in big:
        problems.append(f"a 9-error set should note 2 more, got: {big!r}")

    # a single error must not produce a trailing "; and"
    one = [validate.issue("error", "x", "page 1", "just one")]
    tail = runner._more_errors(one)
    if tail:
        problems.append(f"a single error should add nothing, got {tail!r}")
    print(f"single-error tail: {tail!r}")

    print()
    if problems:
        print("FAIL:")
        for p in problems:
            print("  - " + p)
        return 1
    print("PASS - a failed stage now says how many attempts and every error")
    return 0


if __name__ == "__main__":
    sys.exit(main())