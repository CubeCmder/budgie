"""The closed registry of normalizers, the enum that names them, and ``norm(field, normalizer)``."""
from unittest import TestCase

from budgie.graph import NORMALIZERS, Normalize, get_normalizer, norm


class TestNormalizers(TestCase):
    def test_casefold_strip_strips_then_casefolds(self):
        apply = NORMALIZERS["casefold_strip.v1"].apply
        self.assertEqual(apply("  Chequing "), "chequing")
        self.assertEqual(apply("STRASSE"), apply("straße"))
        self.assertNotEqual(apply("a b"), apply("ab"))  # only the surrounding spaces go

    def test_the_manifest_key_has_name_and_version(self):
        self.assertEqual(get_normalizer(Normalize.CASEFOLD_STRIP).key, "casefold_strip.v1")

    def test_every_member_has_a_version_and_every_version_a_member(self):
        self.assertEqual({n.name for n in NORMALIZERS.values()}, set(Normalize))
        for name in Normalize:
            with self.subTest(name=name):
                newest = get_normalizer(name)
                self.assertIs(NORMALIZERS[newest.key], newest)
                self.assertEqual(newest.version, max(n.version for n in NORMALIZERS.values() if n.name is name))

    def test_the_registry_is_read_only(self):
        with self.assertRaises(TypeError):
            NORMALIZERS["x"] = get_normalizer(Normalize.CASEFOLD_STRIP)  # type: ignore[index]

    def test_only_a_member_of_the_enum_names_a_normalizer(self):
        for bad in ("casefold_strip", "casefold_strip.v1", "shout", lambda text: text, None):
            with self.subTest(bad=bad), self.assertRaises(TypeError):
                norm("name", bad)  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            norm(1, Normalize.CASEFOLD_STRIP)  # type: ignore[arg-type]
