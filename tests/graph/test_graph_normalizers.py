"""The closed registry of normalizers and ``norm(field, name)``."""
from unittest import TestCase

from budgie.graph import NORMALIZERS, SchemaError, get_normalizer, norm


class TestNormalizers(TestCase):
    def test_casefold_strip_strips_then_casefolds(self):
        apply = get_normalizer("casefold_strip.v1").apply
        self.assertEqual(apply("  Chequing "), "chequing")
        self.assertEqual(apply("STRASSE"), apply("straße"))
        self.assertNotEqual(apply("a b"), apply("ab"))  # only the surrounding spaces go

    def test_a_name_without_a_version_means_the_newest(self):
        self.assertEqual(get_normalizer("casefold_strip").key, "casefold_strip.v1")

    def test_the_manifest_key_has_name_and_version(self):
        self.assertEqual(get_normalizer("casefold_strip").key, "casefold_strip.v1")
        self.assertIn("casefold_strip.v1", NORMALIZERS)

    def test_an_unknown_name_or_version_is_refused(self):
        for spec in ("nope", "casefold_strip.v2", "casefold_strip.v0"):
            with self.subTest(spec=spec), self.assertRaises(SchemaError):
                get_normalizer(spec)

    def test_the_registry_is_read_only(self):
        with self.assertRaises(TypeError):
            NORMALIZERS["x"] = get_normalizer("casefold_strip")  # type: ignore[index]

    def test_a_function_is_not_accepted(self):
        with self.assertRaises(TypeError):
            norm("name", lambda text: text)  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            norm(1, "casefold_strip")  # type: ignore[arg-type]
