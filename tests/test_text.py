"""fix_mojibake: EPG text sent as UTF-8 that Enigma2 decoded as Latin-1."""
import unittest

import boxstubs  # noqa: F401  (fakes the receiver's modules)
from TunerSetup.core import fix_mojibake


class FixMojibake(unittest.TestCase):
    def test_repairs_utf8_read_as_latin1(self):
        self.assertEqual(fix_mojibake("S\u00c3\u00a9rie Drame"), "S\u00e9rie Drame")  # "SÃ©rie" -> "Série"

    def test_repairs_letter_whose_second_byte_is_a_control_character(self):
        # "É" is C3 89: read as Latin-1 that is "Ã" + control character U+0089
        self.assertEqual(fix_mojibake("\u00c3\u0089tats-Unis"), "\u00c9tats-Unis")

    def test_repairs_cp1252_variant(self):
        # "’" (E2 80 99) read as cp1252 is "â€™"
        self.assertEqual(fix_mojibake("l\u00e2\u20ac\u2122\u00c3\u00a9t\u00c3\u00a9"), "l\u2019\u00e9t\u00e9")  # "l’été"

    def test_text_mixing_correct_and_mojibake_repairs_the_pairs(self):
        # correct "é" stops the whole-text repair (E9 alone is not UTF-8): the pairs are fixed one by one
        self.assertEqual(fix_mojibake("d\u00e9sastreuse, \u00c3\u00a0 une"), "d\u00e9sastreuse, \u00e0 une")

    def test_pair_whose_second_byte_was_read_as_iso8859_14(self):
        # seen on TMC: "è" (C3 A8) arrived as "Ã" + "Ẁ" (A8 in ISO 8859-14), amid correct "é"
        self.assertEqual(fix_mojibake("relation d\u00e9sastreuse avec son p\u00c3\u1e80re."),
                         "relation d\u00e9sastreuse avec son p\u00e8re.")

    def test_pair_with_a_character_that_is_no_utf8_continuation_is_left(self):
        self.assertEqual(fix_mojibake("caf\u00e9 \u00c3\u0627"), "caf\u00e9 \u00c3\u0627")

    def test_correct_text_is_unchanged(self):
        for s in ("Fran\u00e7ois Mitterrand", "\u00ab Caf\u00e9 \u00bb 20\u00b0", "No\u00ebl \u00e0 l'\u00e9cole",
                  "\u0627\u0644\u062c\u0632\u064a\u0631\u0629", "plain ASCII", "", None):
            self.assertEqual(fix_mojibake(s), s)

    def test_is_idempotent(self):
        once = fix_mojibake("S\u00c3\u00a9rie")
        self.assertEqual(fix_mojibake(once), once)


if __name__ == "__main__":
    unittest.main()
