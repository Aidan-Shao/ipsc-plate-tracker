from __future__ import annotations

import unittest

from recipe import get_plate_format_defaults


class RecipeDefaultsTests(unittest.TestCase):
    def test_24_well_default_volume_is_12ml_per_plate(self) -> None:
        defaults = get_plate_format_defaults("24-well")
        self.assertEqual(defaults["wells_per_plate"], 24)
        self.assertEqual(defaults["per_well_ul"], 500.0)
        self.assertEqual(defaults["full_plate_ul"], 12000.0)

    def test_6_well_default_volume_is_12ml_per_plate(self) -> None:
        defaults = get_plate_format_defaults("6-well")
        self.assertEqual(defaults["wells_per_plate"], 6)
        self.assertEqual(defaults["per_well_ul"], 2000.0)
        self.assertEqual(defaults["full_plate_ul"], 12000.0)


if __name__ == "__main__":
    unittest.main()
