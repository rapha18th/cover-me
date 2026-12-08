"""Every number in docs/door-one.md must come from cover prove output or be a defined constant.

Sources: results/door.json (python tools/cover_prove.py door) and results/A1_*.json.
A number with d decimals matches a source value v when round(v, d) equals it. A number followed
by "%" matches round(100 x v, d). Integers match an integer value exactly or a float rounded to 0
places. Digits glued to letters (S13, R2, H_door) are names, not figures, and are skipped.

Run: python -m unittest tests/test_readme_numbers.py -v
"""
import glob, json, os, re, unittest


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def load(path):
    return json.loads(read(path))


REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOC = os.path.join(REPO, "docs", "door-one.md")

# Defined constants, each with its reason.
CONSTANTS = {
    240: "the 4-minute line in seconds",
    3: "tick_s",
    48: "H_TICK for San Francisco",
    50: "H_door for San Francisco",
    80: "Claim B's registered contour in TICK hops",
    2: "AT and SERVES hops",
    20: "gate margin, flip_H <= H_door - 20",
    24: "below this H_door a live PROFILE replaces the margin",
    10: "denominator of '6 in 10'",
    1710: "NFPA 1710",
    2020: "NFPA 1710 edition year",
    2025: "fit window start year",
    2026: "fit window end year",
}

NUM = re.compile(r"(?<![A-Za-z0-9_.,])(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(%?)")


def numbers(text):
    """(value, decimals, is_percent, token) for every figure in text."""
    text = re.sub(r"`[^`]*`", " ", text)          # code spans name files and statements
    text = re.sub(r"\]\([^)]*\)", "]", text)      # link targets
    out = []
    for m in NUM.finditer(text):
        whole, frac, pct = m.group(1), m.group(2) or "", m.group(3)
        end = m.end()
        if end < len(text) and (text[end].isalpha() or text[end] == "_") and not pct:
            continue                               # glued to a following name
        tok = whole.replace(",", "") + frac
        out.append((float(tok), len(frac) - 1 if frac else 0, bool(pct), m.group(0)))
    return out


def walk(o):
    if isinstance(o, bool):
        return
    if isinstance(o, (int, float)):
        yield o
    elif isinstance(o, dict):
        for k, v in o.items():
            # dict keys that are numbers (e.g. the 90% line's "14") count too
            if isinstance(k, str) and re.fullmatch(r"\d+", k):
                yield int(k)
            yield from walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from walk(v)


def source_values():
    vals = []
    for p in [os.path.join(REPO, "results", "door.json")] + sorted(glob.glob(os.path.join(REPO, "results", "A1_*.json"))):
        vals += list(walk(load(p)))
    return vals


def matches(x, d, pct, vals):
    for v in vals:
        w = 100 * v if pct else v
        if d == 0:
            if isinstance(w, int) and w == x:
                return True
            if round(float(w)) == x:
                return True
        elif round(float(w), d) == x:
            return True
    return False


class ReadmeNumbers(unittest.TestCase):
    def test_every_number_has_a_source(self):
        text = read(DOC)
        vals = source_values()
        found = numbers(text)
        self.assertGreater(len(found), 30, "too few figures parsed; the extractor is broken")
        orphans = [tok for x, d, pct, tok in found
                   if not (d == 0 and not pct and int(x) in CONSTANTS) and not matches(x, d, pct, vals)]
        self.assertEqual(orphans, [], "numbers in docs/door-one.md with no source: %s" % orphans)

    def test_headline_figures_are_exact(self):
        """The headline counts must equal door.json exactly, never by rounding."""
        door = load(os.path.join(REPO, "results", "door.json"))
        text = read(DOC)
        h, b = door["headline"], door["band"]
        for key in ("all_ready", "s13_out", "s13_s43_out", "added_by_s13", "added_by_s43_after_s13"):
            self.assertIn("{:,}".format(h[key]), text, key)
        self.assertIn("{:,}".format(b["people_beyond_low"]), text)
        self.assertIn("{:,}".format(b["people_beyond_high"]), text)
        self.assertIn("{:,}".format(door["pale_line"]["people_beyond"]), text)
        self.assertEqual(door["rule"]["H_door"], 50)
        self.assertEqual(door["rule"]["H_TICK"], 48)

    def test_extractor(self):
        got = [(x, d, p) for x, d, p, _ in numbers("S13 and R2 skip; 63,282 people, 80.2%, 0.818 x 3 s; `S49 99`")]
        self.assertEqual(got, [(63282.0, 0, False), (80.2, 1, True), (0.818, 3, False), (3.0, 0, False)])

    def test_orphan_is_caught(self):
        vals = source_values()
        self.assertFalse(matches(12345.0, 0, False, vals))
        self.assertFalse(matches(63.3, 1, True, [0.6307]))
        self.assertTrue(matches(63.1, 1, True, [0.6307]))


if __name__ == "__main__":
    unittest.main()
