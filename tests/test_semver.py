"""Tests for SemVer 2.0.0 / PEP 440 version comparison and VersionSet Boolean algebra."""

import unittest

from depproof.semver import Version, VersionSet, filter_versions, parse_constraint


class TestVersionParsingAndOrdering(unittest.TestCase):
    def test_semver_precedence_chain(self) -> None:
        # Official SemVer 2.0.0 Section 11 precedence example
        ordered = [
            "1.0.0-alpha",
            "1.0.0-alpha.1",
            "1.0.0-alpha.beta",
            "1.0.0-beta",
            "1.0.0-beta.2",
            "1.0.0-beta.11",
            "1.0.0-rc.1",
            "1.0.0",
            "1.0.0.post1",
            "1.0.1",
        ]
        parsed = [Version.parse(s) for s in ordered]
        for i in range(len(parsed) - 1):
            self.assertLess(parsed[i], parsed[i + 1], f"{ordered[i]} should be < {ordered[i+1]}")

    def test_build_metadata_ignored_in_equality(self) -> None:
        v1 = Version.parse("1.2.3+build.1")
        v2 = Version.parse("1.2.3+build.2")
        self.assertEqual(v1, v2)
        self.assertEqual(hash(v1), hash(v2))

    def test_pep440_prereleases_and_v_prefix(self) -> None:
        self.assertLess(Version.parse("2.0.0a1"), Version.parse("2.0.0b1"))
        self.assertLess(Version.parse("2.0.0b2"), Version.parse("2.0.0rc1"))
        self.assertLess(Version.parse("2.0.0rc1"), Version.parse("v2.0.0"))
        self.assertEqual(Version.parse("v1.2"), Version.parse("1.2.0"))

    def test_invalid_version_raises(self) -> None:
        with self.assertRaises(ValueError):
            Version.parse("not-a-version")
        with self.assertRaises(ValueError):
            Version.parse("1.2.3-")


class TestVersionSetAlgebra(unittest.TestCase):
    def test_touching_intervals_merge_to_any(self) -> None:
        a = parse_constraint("<1.0.0")
        b = parse_constraint(">=1.0.0")
        self.assertTrue(a.union(b).is_any())
        self.assertTrue(a.intersect(b).is_empty())

        c = parse_constraint("<1.0.0")
        d = parse_constraint("=1.0.0")
        e = parse_constraint(">1.0.0")
        self.assertTrue(c.union(d).union(e).is_any())

    def test_boolean_algebra_laws(self) -> None:
        samples = [
            parse_constraint("^1.2.0"),
            parse_constraint(">=1.5.0 <3.0.0, !=2.0.1"),
            parse_constraint("<1.0.0 || >=2.5.0"),
            parse_constraint("=2.0.0"),
            VersionSet.empty(),
            VersionSet.any(),
        ]
        for a in samples:
            # Double negation
            self.assertEqual(a.complement().complement(), a)
            # Law of excluded middle & contradiction
            self.assertTrue(a.union(a.complement()).is_any())
            self.assertTrue(a.intersect(a.complement()).is_empty())
            for b in samples:
                # De Morgan's laws
                self.assertEqual(
                    a.union(b).complement(),
                    a.complement().intersect(b.complement()),
                )
                self.assertEqual(
                    a.intersect(b).complement(),
                    a.complement().union(b.complement()),
                )

    def test_multi_ecosystem_syntax(self) -> None:
        # Caret ^1.2.3, ^0.2.3, ^0.0.3
        self.assertEqual(parse_constraint("^1.2.3"), parse_constraint(">=1.2.3 <2.0.0"))
        self.assertEqual(parse_constraint("^0.2.3"), parse_constraint(">=0.2.3 <0.3.0"))
        self.assertEqual(parse_constraint("^0.0.3"), parse_constraint(">=0.0.3 <0.0.4"))

        # Tilde & PEP 440 ~=
        self.assertEqual(parse_constraint("~1.2.3"), parse_constraint(">=1.2.3 <1.3.0"))
        self.assertEqual(parse_constraint("~=1.4.2"), parse_constraint(">=1.4.2 <1.5.0"))
        self.assertEqual(parse_constraint("~=1.4"), parse_constraint(">=1.4.0 <2.0.0"))

        # Wildcards & hyphen
        self.assertEqual(parse_constraint("1.2.x"), parse_constraint(">=1.2.0 <1.3.0"))
        self.assertEqual(parse_constraint("1.*"), parse_constraint(">=1.0.0 <2.0.0"))
        self.assertEqual(parse_constraint("1.2.0 - 2.3.4"), parse_constraint(">=1.2.0 <=2.3.4"))
        self.assertEqual(parse_constraint("1.2 - 2.3"), parse_constraint(">=1.2.0 <2.4.0"))

        # Exclusion & disjunction
        neq = parse_constraint("!=1.4.3")
        self.assertFalse(neq.contains(Version.parse("1.4.3")))
        self.assertTrue(neq.contains(Version.parse("1.4.2")))
        self.assertEqual(neq.pretty(), "!=1.4.3")

    def test_prerelease_filtering(self) -> None:
        vers = [Version.parse(v) for v in ["1.0.0", "1.1.0-alpha.1", "1.1.0", "2.0.0-rc.1"]]
        c = parse_constraint(">=1.0.0 <3.0.0")
        self.assertEqual(
            [str(v) for v in filter_versions(vers, c, include_prereleases=False)],
            ["1.0.0", "1.1.0"],
        )
        self.assertEqual(
            [str(v) for v in filter_versions(vers, c, include_prereleases=True)],
            ["1.0.0", "1.1.0-alpha.1", "1.1.0", "2.0.0-rc.1"],
        )
        # Explicit prerelease opt-in on matching triple
        c_pre = parse_constraint(">=1.1.0-alpha.1 <2.0.0")
        self.assertEqual(
            [str(v) for v in filter_versions(vers, c_pre, include_prereleases=False)],
            ["1.1.0-alpha.1", "1.1.0"],
        )


if __name__ == "__main__":
    unittest.main()
