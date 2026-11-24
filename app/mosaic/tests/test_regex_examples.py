import re
import unittest

from mosaic.components.api.regex_examples import regex_examples


class TestRegexExamples(unittest.TestCase):
    def test_generated_examples_match_patterns_and_are_distinct(self) -> None:
        """
        Verify examples from common catalogue patterns and a literal-only pattern.
        """
        for pattern, expected_count in (
            (r'^[a-z0-9]+(?:-[a-z0-9]+)*$', 3),
            (r'[A-Z][A-Z0-9._]{0,47}', 3),
            (r'(FOO|BAR)-\d{2}', 3),
            (r'only-value', 1),
        ):
            with self.subTest(pattern=pattern):
                examples = regex_examples(pattern)
                self.assertEqual(len(examples), expected_count)
                self.assertEqual(len(set(examples)), expected_count)
                self.assertTrue(all(re.fullmatch(pattern, example) for example in examples))
                self.assertEqual(regex_examples(pattern), examples)

    def test_skips_unsupported_or_expensive_patterns(self) -> None:
        """
        Verify that unsupported constructs and oversized repeats yield no examples.
        """
        for pattern in (
            r'(?=abc)abc',
            r'(?:a?){1000000}',
            r'a{65}',
            r'a*' * 14 + r'a{64}',
            r'[\x00-\x02]',
        ):
            with self.subTest(pattern=pattern):
                self.assertEqual(regex_examples(pattern), ())

    def test_prefers_readable_examples_when_the_pattern_allows_them(self) -> None:
        """
        Verify complete words, useful prefixes and readable numeric examples.
        """
        namespaces = regex_examples(r'^[a-z0-9]+(?:-[a-z0-9]+)*$')
        self.assertTrue(any(namespace.isalpha() for namespace in namespaces))
        self.assertTrue(any('-' in namespace for namespace in namespaces))
        self.assertEqual(len(regex_examples(r'demo-[a-z]+')), 3)
        short_words = regex_examples(r'[a-z]{3}')
        self.assertEqual(len(short_words), 3)
        self.assertTrue(set(short_words).issubset(
            {'app', 'bay', 'box', 'hub', 'lab', 'map', 'oak', 'sun', 'web'}
        ))
        self.assertTrue(set(regex_examples(r'\d{3}')).issubset(
            {'101', '123', '202', '205', '360', '409'}
        ))

    def test_uses_stable_choices_that_vary_with_the_pattern(self) -> None:
        """
        Verify equivalent regexes can show different words and regeneration is stable.
        """
        pattern = r'^[a-z]+$'
        examples = regex_examples(pattern)
        self.assertNotEqual(set(examples), set(regex_examples(r'[a-z]+')))
        regex_examples.cache_clear()
        self.assertEqual(regex_examples(pattern), examples)
