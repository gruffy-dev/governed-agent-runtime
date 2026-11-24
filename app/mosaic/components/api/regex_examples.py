import re
from functools import lru_cache
from random import Random
from string import ascii_letters, ascii_lowercase, digits

_MAX_LENGTH = 64
_MAX_MATCH_WORK = 4096
_CHARACTERS = ascii_letters + digits + '-._ '
_EXAMPLE_WORDS = (
    'app', 'batch', 'bay', 'blue', 'box', 'cache', 'catalogue', 'client', 'demo',
    'events', 'garden', 'green', 'harbour', 'hub', 'ingest', 'inventory', 'lab',
    'lake', 'logs', 'map', 'north', 'oak', 'orders', 'portal', 'queue', 'river',
    'sample', 'search', 'service', 'south', 'status', 'storage', 'sun', 'team',
    'web', 'worker',
)
_EXAMPLE_NUMBERS = ('12', '24', '42', '101', '205', '360', '2026', '4096', '1234567890')
_READABLE_VALUES = (
    *_EXAMPLE_WORDS, *_EXAMPLE_NUMBERS,
    'app-2', 'team-blue', 'north-cache', 'garden-42', 'demo24', 'portal205',
    'worker_12', 'status_24', 'orders.queue', 'inventory.events', 'service2026',
)
_CATEGORIES = {
    'CATEGORY_DIGIT': digits,
    'CATEGORY_NOT_DIGIT': ascii_lowercase,
    'CATEGORY_WORD': ascii_letters + digits + '_',
    'CATEGORY_NOT_WORD': '-. ',
    'CATEGORY_SPACE': ' ',
    'CATEGORY_NOT_SPACE': ascii_letters + digits,
}
_ANCHORS = {'AT_BEGINNING', 'AT_BEGINNING_STRING', 'AT_END', 'AT_END_STRING'}
_REPEATS = {'MAX_REPEAT', 'MIN_REPEAT', 'POSSESSIVE_REPEAT'}


@lru_cache(maxsize=512)
def regex_examples(pattern: str) -> tuple[str, ...]:
    """
    Generate up to three distinct printable examples that fully match a pattern.

    :param pattern Configured semantic input validation regex.

    :return Verified examples, or an empty tuple for unsupported patterns.
    """
    if len(pattern) > 384:
        return ()
    try:
        # Use Python's own syntax tree. If its private parser changes, skip examples.
        tree = re._parser.parse(pattern)
        if tree.getwidth()[0] > _MAX_LENGTH:
            return ()
        matcher = re.compile(pattern)
        random = Random(pattern)
        minimum, maximum = tree.getwidth()
        examples = {
            sample
            for word in _READABLE_VALUES
            for sample in (word, word.upper())
            if minimum <= len(sample) <= min(maximum, _MAX_LENGTH)
            and _match_work(tree, sample) <= _MAX_MATCH_WORK
            and matcher.fullmatch(sample)
        }
        if len(examples) < 3:
            for _ in range(16):
                try:
                    sample = _sample(tree, random)
                except OverflowError:
                    continue
                if not sample or not sample.isprintable() or sample in examples:
                    continue
                if _match_work(tree, sample) <= _MAX_MATCH_WORK and matcher.fullmatch(sample):
                    examples.add(sample)
        ordered = sorted(examples, key=lambda sample: (len(sample), sample))
        if len(ordered) <= 3:
            return tuple(ordered)
        words = [sample for sample in ordered if sample.isalpha()]
        word = random.choice(words or ordered)
        remaining = [sample for sample in ordered if sample != word]
        separated = [sample for sample in remaining if any(char in sample for char in '-._/')]
        varied = random.choice(separated or remaining)
        remaining.remove(varied)
        longer = random.choice(remaining[len(remaining) // 2:])
        return word, varied, longer
    except (AttributeError, IndexError, KeyError, OverflowError, RecursionError, ValueError, re.error):
        return ()


def _sample(tree, random: Random) -> str:
    """
    Draw one short example from a supported portion of the regex tree.

    :param tree Parsed regex sequence.
    :param random Seeded source of character, branch and length choices.

    :return Candidate text for verification.
    """
    tokens = []
    length = 0
    for opcode, value in tree:
        operation = opcode.name
        if operation == 'LITERAL':
            token = chr(value)
        elif operation == 'IN':
            token = random.choice(_character_class(value))
        elif operation == 'CATEGORY':
            token = random.choice(_CATEGORIES[value.name])
        elif operation == 'ANY':
            token = random.choice(ascii_lowercase)
        elif operation == 'NOT_LITERAL':
            token = random.choice(_CHARACTERS.replace(chr(value), ''))
        elif operation == 'AT' and value.name in _ANCHORS:
            continue
        elif operation == 'SUBPATTERN':
            token = _sample(value[3], random)
        elif operation == 'BRANCH':
            token = _sample(random.choice(value[1]), random)
        elif operation in _REPEATS:
            minimum, maximum, repeated = value
            width = repeated.getwidth()[0]
            if width == 0 or width * minimum > _MAX_LENGTH:
                raise ValueError('Unsupported repetition for catalogue examples')
            maximum = min(maximum, _MAX_LENGTH // width)
            token = _sample_word(repeated, minimum, maximum, random)
            if token is None:
                count = random.randint(minimum, min(maximum, minimum + 2))
                token = ''.join(_sample(repeated, random) for _ in range(count))
        else:
            raise ValueError('Unsupported regex for catalogue examples')
        length += len(token)
        if length > _MAX_LENGTH:
            raise OverflowError('Catalogue example exceeds the length limit')
        tokens.append(token)
    return ''.join(tokens)


def _sample_word(tree, minimum: int, maximum: int, random: Random) -> str | None:
    """
    Find a readable value for a repeated character class.

    :param tree Parsed repeated sequence.
    :param minimum Minimum repeat length.
    :param maximum Maximum repeat length within the example limit.
    :param random Seeded source of variation.

    :return A matching word, number or useful prefix if available.
    """
    if len(tree) != 1 or maximum == 0:
        return None
    opcode, value = tree[0]
    if opcode.name == 'IN':
        characters = _character_class(value)
    elif opcode.name == 'CATEGORY':
        characters = _CATEGORIES[value.name]
    elif opcode.name == 'ANY':
        characters = _CHARACTERS
    else:
        return None
    candidates = [
        prefix
        for word in (*_EXAMPLE_WORDS, *_EXAMPLE_NUMBERS)
        for prefix in (word[:maximum], word[:maximum].upper())
        if len(prefix) >= minimum and all(char in characters for char in prefix)
    ]
    return random.choice(candidates) if candidates else None


def _character_class(items) -> str:
    """
    Choose representative printable characters for a regex character class.

    :param items Parsed class entries.

    :return Candidate characters for sampling.
    """
    negated = items[0][0].name == 'NEGATE'
    choices = []
    for opcode, value in items[negated:]:
        if opcode.name == 'LITERAL':
            choices.append(chr(value))
        elif opcode.name == 'RANGE':
            low, high = value
            choices.extend(char for char in _CHARACTERS if low <= ord(char) <= high)
            if not negated:
                choices.extend(chr(code) for code in (low, (low + high) // 2, high))
        elif opcode.name == 'CATEGORY':
            if negated:
                raise ValueError('Unsupported negated category for catalogue examples')
            choices.extend(_CATEGORIES[value.name])
        else:
            raise ValueError('Unsupported character class for catalogue examples')
    if negated:
        return ''.join(char for char in _CHARACTERS if char not in choices)
    return ''.join(dict.fromkeys(char for char in choices if char.isprintable()))


def _match_work(tree, sample: str) -> int:
    """
    Bound the branching work before validating a candidate with Python's matcher.

    :param tree Parsed regex sequence.
    :param sample Candidate text to be verified.

    :return Conservative number of possible matching paths.
    """
    paths = 1
    for opcode, value in tree:
        operation = opcode.name
        if operation == 'SUBPATTERN':
            paths *= _match_work(value[3], sample)
        elif operation == 'BRANCH':
            paths *= sum(_match_work(branch, sample) for branch in value[1])
        elif operation in _REPEATS:
            minimum, maximum, repeated = value
            width = repeated.getwidth()[0]
            if width == 0:
                return _MAX_MATCH_WORK + 1
            count = min(maximum, len(sample) // width)
            first_opcode, first_value = repeated[0]
            if first_opcode.name == 'LITERAL' and chr(first_value) in '-._/':
                # Each repeat consumes one separator, regardless of regex flags.
                count = min(count, sample.count(chr(first_value)))
            paths *= max(1, count - minimum + 1) * _match_work(repeated, sample) ** count
        elif operation not in ('LITERAL', 'NOT_LITERAL', 'ANY', 'IN', 'CATEGORY') and (
            operation != 'AT' or value.name not in _ANCHORS
        ):
            return _MAX_MATCH_WORK + 1
        if paths > _MAX_MATCH_WORK:
            return _MAX_MATCH_WORK + 1
    return paths
