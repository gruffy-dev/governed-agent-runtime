import re
from functools import lru_cache
from random import Random
from string import ascii_letters, ascii_lowercase, digits

_MAX_LENGTH = 64
_MAX_MATCH_WORK = 4096
_CHARACTERS = ascii_letters + digits + '-._ '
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
        random = Random(0)
        examples = set()
        for _ in range(16):
            try:
                sample = _sample(tree, random)
            except OverflowError:
                continue
            if not sample or not sample.isprintable() or sample in examples:
                continue
            if _match_work(tree, len(sample)) <= _MAX_MATCH_WORK and matcher.fullmatch(sample):
                examples.add(sample)
        ordered = sorted(examples, key=lambda sample: (len(sample), sample))
        if len(ordered) < 3:
            return tuple(ordered)
        return ordered[0], ordered[len(ordered) // 2], ordered[-1]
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
            count = random.randint(minimum, min(maximum, minimum + 2, _MAX_LENGTH // width))
            token = ''.join(_sample(repeated, random) for _ in range(count))
        else:
            raise ValueError('Unsupported regex for catalogue examples')
        length += len(token)
        if length > _MAX_LENGTH:
            raise OverflowError('Catalogue example exceeds the length limit')
        tokens.append(token)
    return ''.join(tokens)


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
            if negated:
                choices.extend(char for char in _CHARACTERS if low <= ord(char) <= high)
            else:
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


def _match_work(tree, length: int) -> int:
    """
    Bound the branching work before validating a candidate with Python's matcher.

    :param tree Parsed regex sequence.
    :param length Length of the generated candidate.

    :return Conservative number of possible matching paths.
    """
    paths = 1
    for opcode, value in tree:
        operation = opcode.name
        if operation == 'SUBPATTERN':
            paths *= _match_work(value[3], length)
        elif operation == 'BRANCH':
            paths *= sum(_match_work(branch, length) for branch in value[1])
        elif operation in _REPEATS:
            minimum, maximum, repeated = value
            width = repeated.getwidth()[0]
            if width == 0:
                return _MAX_MATCH_WORK + 1
            count = min(maximum, length // width)
            paths *= max(1, count - minimum + 1) * _match_work(repeated, length) ** count
        elif operation not in ('LITERAL', 'NOT_LITERAL', 'ANY', 'IN', 'CATEGORY') and (
            operation != 'AT' or value.name not in _ANCHORS
        ):
            return _MAX_MATCH_WORK + 1
        if paths > _MAX_MATCH_WORK:
            return _MAX_MATCH_WORK + 1
    return paths
