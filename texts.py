"""Pull the to-dos out of text someone sent you (a spouse's messages, say), by fixed rules.

Only lines that look like a task are kept, so chat like "ok love you" or "running late" is
skipped. A line looks like a task when it asks you for something ("can you pick up milk?"),
says something is needed ("we need eggs", "out of coffee"), or starts with an action word
("call the school"). Nothing is saved here: callers show the result and you confirm.
"""

import re

MAX_TASKS = 8
MAX_LENGTH = 200

ACTIONS = ("buy get grab pick call book schedule pay send take bring drop make check ask order "
           "clean fix cancel renew sign email text return pack wash feed walk find put finish "
           "pickup reply sort fill mail print water charge change cook set register apply "
           "confirm remind update unload load vacuum mow empty").split()
STARTS = re.compile(rf"(?i)^(?:{'|'.join(ACTIONS)})\b")
ASKS = re.compile(
    r"(?i)\b(?:can|could|will|would)\s+you\b|\bplease\b|\bneed(?:s)?\s+(?:to|you)\b|\bneed\s+\w|"
    r"\bhave\s+to\b|\bdon'?t\s+forget\b|\bdo\s+not\s+forget\b|\bremember\s+to\b|\bmake\s+sure\b|"
    r"\bon\s+your\s+way\b|\bwhen\s+you\s+(?:get|go|can)\b|\b(?:we(?:'re|\s+are)?|i(?:'m|\s+am)?)\s+"
    r"(?:out|low|almost\s+out)\s+of\b|\bout\s+of\b|\bto-?do\b|\breminder\b|\bdon'?t\s+let\s+me\s+forget\b")
LEAD = re.compile(
    r"(?i)^(?:(?:hey|hi|ok|okay|also|and|oh|btw|so|then)[,!]?\s+)*"
    r"(?:(?:can|could|will|would)\s+you\s+(?:please\s+)?|please\s+|"
    r"(?:don'?t|do\s+not)\s+forget\s+(?:to\s+)?|remember\s+to\s+|make\s+sure\s+(?:you\s+)?(?:to\s+)?|"
    r"(?:we|you|i)\s+(?:still\s+)?need\s+(?:you\s+)?to\s+|(?:we|you|i)\s+have\s+to\s+|"
    r"when\s+you\s+(?:get|go)\s+(?:home\s+)?(?:can\s+you\s+)?)?")
TAIL = re.compile(r"(?i)[\s,.!?;:-]*(?:please|thanks|thank\s+you|thx|pls)?[\s,.!?;:-]*$")
SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
FORWARD = re.compile(r"^\[?[^\]\n]{1,40}\]?:\s+")  # "Anna: " or "[9:41 AM] Anna: " chat prefixes


def segments(text):
    """The separate lines and sentences of a message, with chat prefixes and bullets removed."""
    found = []
    for piece in SENTENCE.split(text or ""):
        piece = re.sub(r"^\s*(?:[-*•\d]+[.)]?\s+)", "", piece.strip())
        piece = re.sub(r"^\[[^\]]{1,30}\]\s*", "", piece)  # [9:41 AM]
        piece = FORWARD.sub("", piece) if re.match(r"^[A-Z][\w ]{0,20}:\s", piece) else piece
        if piece:
            found.append(piece)
    return found


def tidy(piece):
    """'Can you please pick up milk?' becomes 'Pick up milk'."""
    piece = TAIL.sub("", LEAD.sub("", piece.strip(), count=1)).strip()
    piece = re.sub(r"(?i)^we(?:'re|\s+are)?\s+(?:almost\s+)?out\s+of\s+(.+)$", r"Buy \1", piece)
    piece = re.sub(r"(?i)^(?:we|i)\s+need\s+(.+)$", r"Get \1", piece)
    piece = re.sub(r"(?i)^out\s+of\s+(.+)$", r"Buy \1", piece)
    piece = re.sub(r"\s+", " ", piece).replace(";", ",")
    return (piece[:1].upper() + piece[1:])[:MAX_LENGTH]


NOT_TASKS = re.compile(r"(?i)\b(?:can|could|will|would)\s+you\s+(?:believe|imagine|guess|tell|say)\b")


def looks_like_task(piece):
    return not NOT_TASKS.search(piece) and bool(ASKS.search(piece) or STARTS.match(LEAD.sub("", piece.strip(), count=1)))


def find_tasks(text):
    """The to-dos in some text: a list of short strings, empty when nothing looks like a task."""
    tasks = []
    for piece in segments(text):
        if looks_like_task(piece):
            task = tidy(piece)
            if len(task) >= 3 and task.lower() not in (t.lower() for t in tasks):
                tasks.append(task)
    return tasks[:MAX_TASKS]
