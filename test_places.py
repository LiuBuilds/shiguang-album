"""Public reference positions and synthetic inputs only."""
import json
import unittest

from model_assets import ASSETS
from places import in_shenzhen


class ShenzhenTest(unittest.TestCase):
    def test_municipal_districts_and_detached_area(self):
        for name, lat, lon in [
            ("福田", 22.5431, 114.0579), ("南山", 22.54, 113.93),
            ("罗湖", 22.55, 114.13), ("盐田", 22.56, 114.24),
            ("宝安", 22.63, 113.81), ("龙岗", 22.72, 114.25),
            ("龙华", 22.66, 114.03), ("坪山", 22.69, 114.35),
            ("光明", 22.77, 113.93), ("大鹏", 22.59, 114.47),
            ("深汕特别合作区", 22.82, 115.02),
        ]:
            with self.subTest(name=name):
                self.assertTrue(in_shenzhen(lat, lon))

    def test_neighbors_including_locations_within_the_same_bounding_box(self):
        for name, lat, lon in [
            ("香港九龙", 22.32, 114.17), ("香港新界", 22.50, 114.08),
            ("香港北区", 22.53, 114.16), ("东莞", 23.02, 113.75),
            ("东莞凤岗", 22.749, 114.097), ("香港口岸内环", 22.495, 113.944),
            ("惠州惠阳", 22.82, 114.38), ("惠州大亚湾", 22.72, 114.52),
            ("广州", 23.1291, 113.2644),
        ]:
            with self.subTest(name=name):
                self.assertFalse(in_shenzhen(lat, lon))

    def test_boundary_vertex_and_midpoint(self):
        rings = json.loads((ASSETS / "shenzhen.json").read_bytes())["outer"]
        (a, b), (c, d) = rings[0][:2]
        self.assertTrue(in_shenzhen(b, a))
        self.assertTrue(in_shenzhen((b + d) / 2, (a + c) / 2))

    def test_missing_malformed_or_transposed(self):
        for coords in [(None, None), (None, 114), (22, None), (22.54, "114.1"),
                       (float("nan"), 114.1), (22.54, float("inf")),
                       (0, 0), (114.0579, 22.5431)]:
            self.assertIs(in_shenzhen(*coords), False)


if __name__ == "__main__":
    unittest.main()
