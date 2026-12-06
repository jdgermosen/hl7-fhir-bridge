"""Parse HL7 v2 messages into segments, fields, repetitions and components.

HL7 v2 is delimited text. A message is a list of segments (one per line). Each segment is a
list of fields separated by "|". A field can repeat ("~"), and each repetition can have
components ("^") and subcomponents ("&"):

    PID|1||MRN100001^^^GENHOSP^MR~900111^^^GENHOSP^PI||TESTPATIENT^ALEX
           |-- repetition 1 -----| |-- repetition 2 -|  |-- components --|

A message declares its own delimiters in MSH-1 and MSH-2, so the parser reads them from each
message instead of assuming the usual ones.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# "" in a field is an explicit null: the sender is telling us to clear the value. That is
# different from an empty field, which means "not sent, leave it as it is". The parser keeps
# the two apart; the mapping to FHIR decides what to do with each.
HL7_NULL = '""'

SEGMENT_NAME = re.compile(r"^[A-Z][A-Z0-9]{2}$")
# A path like PID-5, PID-5.2, PID-3[2].4 or PID-11.1.2 (segment-field[repetition].component.sub)
PATH = re.compile(r"^([A-Z][A-Z0-9]{2})-(\d+)(?:\[(\d+)\])?(?:\.(\d+))?(?:\.(\d+))?$")

Component = list[str]  # subcomponents
Repetition = list[Component]  # components


class HL7ParseError(ValueError):
    """The text is not a structurally valid HL7 v2 message."""


@dataclass(frozen=True)
class Delimiters:
    field: str = "|"
    component: str = "^"
    repetition: str = "~"
    escape: str = "\\"
    subcomponent: str = "&"

    @property
    def encoding_characters(self) -> str:
        """The MSH-2 value for these delimiters."""
        return self.component + self.repetition + self.escape + self.subcomponent


@dataclass
class Segment:
    name: str
    # fields[n] is field n, numbered the way HL7 numbers them (from 1). fields[0] is unused.
    fields: list[list[Repetition]]
    # The original text of the segment, kept so fields can be copied unchanged into replies.
    raw: str

    def repetitions(self, n: int) -> list[Repetition]:
        """Every repetition of field n, or an empty list if the field was not sent."""
        if n < 1 or n >= len(self.fields):
            return []
        return self.fields[n]

    def value(self, n: int, component: int = 1, subcomponent: int = 1, repetition: int = 1) -> str:
        """One unescaped value. Anything not present returns an empty string."""
        reps = self.repetitions(n)
        if repetition > len(reps):
            return ""
        return pick(reps[repetition - 1], component, subcomponent)

    def raw_field(self, n: int, field_separator: str) -> str:
        """Field n exactly as it appeared in the message, still escaped."""
        parts = self.raw.split(field_separator)
        if self.name == "MSH":
            # MSH-1 is the field separator itself, so MSH field n is at split index n - 1.
            if n == 1:
                return field_separator
            index = n - 1
        else:
            index = n
        return parts[index] if 0 < index < len(parts) else ""


@dataclass
class Message:
    segments: list[Segment]
    delimiters: Delimiters

    def first(self, name: str) -> Segment | None:
        return next((s for s in self.segments if s.name == name), None)

    def all(self, name: str) -> list[Segment]:
        return [s for s in self.segments if s.name == name]

    def get(self, path: str) -> str:
        """Read a value by path from the first segment with that name, e.g. get("PID-5.2")."""
        match = PATH.match(path)
        if not match:
            raise ValueError(f"not an HL7 path: {path!r}")
        name, field, repetition, component, subcomponent = match.groups()
        segment = self.first(name)
        if segment is None:
            return ""
        return segment.value(
            int(field), int(component or 1), int(subcomponent or 1), int(repetition or 1)
        )

    def raw_field(self, name: str, n: int) -> str:
        segment = self.first(name)
        return segment.raw_field(n, self.delimiters.field) if segment else ""

    @property
    def control_id(self) -> str:
        """MSH-10: the sender's unique ID for this message, echoed back in the ACK."""
        return self.get("MSH-10")

    @property
    def event(self) -> str:
        """MSH-9.2: the trigger event, e.g. A01."""
        return self.get("MSH-9.2")


def pick(repetition: Repetition, component: int = 1, subcomponent: int = 1) -> str:
    if component > len(repetition) or subcomponent > len(repetition[component - 1]):
        return ""
    return repetition[component - 1][subcomponent - 1]


def parse(text: str) -> Message:
    # The standard separates segments with a carriage return, but messages that pass through
    # files, HTTP or email often arrive with \n or \r\n, so accept all three.
    lines = [line for line in re.split(r"\r\n|\n|\r", text.strip()) if line.strip()]
    if not lines or not lines[0].startswith("MSH"):
        raise HL7ParseError("a message must start with an MSH segment")

    header = lines[0]
    if len(header) < 8:
        raise HL7ParseError("the MSH segment is too short to declare its delimiters")
    field_sep = header[3]
    encoding = header[4:].split(field_sep, 1)[0]
    # HL7 2.7+ may add a fifth character (truncation, usually "#"); only the first four matter.
    if len(encoding) < 4 or len(set(encoding[:4] + field_sep)) != 5:
        raise HL7ParseError("MSH-2 must declare four distinct encoding characters")
    delimiters = Delimiters(field_sep, encoding[0], encoding[1], encoding[2], encoding[3])

    segments = []
    for number, line in enumerate(lines, start=1):
        name = line[:3]
        if not SEGMENT_NAME.match(name) or (len(line) > 3 and line[3] != field_sep):
            raise HL7ParseError(f"line {number} is not a valid segment: {line[:20]!r}")
        raw_fields = line.split(field_sep)
        if name == "MSH":
            # MSH-1 is the separator and MSH-2 the encoding characters: store them as they are
            # instead of splitting them, or "^~\&" would be read as components and escapes.
            fields = [[], [[[field_sep]]], [[[raw_fields[1]]]]]
            fields += [_parse_field(f, delimiters) for f in raw_fields[2:]]
        else:
            fields = [[]] + [_parse_field(f, delimiters) for f in raw_fields[1:]]
        segments.append(Segment(name, fields, line))
    return Message(segments, delimiters)


def _parse_field(raw: str, d: Delimiters) -> list[Repetition]:
    if raw == "":
        return []
    # Split first, then unescape each piece. An escaped delimiter (like \S\ for "^") is not a
    # real delimiter, so it must survive the split and only become "^" afterwards.
    return [
        [
            [unescape(sub, d) for sub in component.split(d.subcomponent)]
            for component in repetition.split(d.component)
        ]
        for repetition in raw.split(d.repetition)
    ]


def decode(data: bytes) -> str:
    """Bytes off the wire to text. HL7 v2 defaults to ASCII, but many senders use Latin-1
    (MSH-18 "8859/1") for accented names; anything that is not valid UTF-8 is read as Latin-1."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def unescape(text: str, d: Delimiters = Delimiters()) -> str:
    if d.escape not in text:
        return text
    out = []
    i = 0
    while i < len(text):
        if text[i] != d.escape:
            out.append(text[i])
            i += 1
            continue
        end = text.find(d.escape, i + 1)
        if end == -1:  # an escape that never closes is kept as plain text
            out.append(text[i:])
            break
        out.append(_decode_escape(text[i + 1 : end], d, text[i : end + 1]))
        i = end + 1
    return "".join(out)


def _decode_escape(sequence: str, d: Delimiters, original: str) -> str:
    simple = {
        "F": d.field,
        "S": d.component,
        "T": d.subcomponent,
        "R": d.repetition,
        "E": d.escape,
        ".br": "\n",
    }
    if sequence in simple:
        return simple[sequence]
    hex_digits = sequence[1:]
    if sequence.startswith("X") and hex_digits and len(hex_digits) % 2 == 0:
        try:
            return bytes.fromhex(hex_digits).decode("latin-1")
        except ValueError:
            pass
    # Formatting and character-set sequences (\H\, \N\, \C..\ ...) are kept unchanged.
    return original


def escape(text: str, d: Delimiters = Delimiters()) -> str:
    """Escape delimiter characters so text can be placed inside a field."""
    replacements = {
        d.escape: f"{d.escape}E{d.escape}",
        d.field: f"{d.escape}F{d.escape}",
        d.component: f"{d.escape}S{d.escape}",
        d.subcomponent: f"{d.escape}T{d.escape}",
        d.repetition: f"{d.escape}R{d.escape}",
    }
    # Character by character, so the escape character added for one delimiter is never
    # escaped a second time.
    return "".join(replacements.get(ch, ch) for ch in text)
