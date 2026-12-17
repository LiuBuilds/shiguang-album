"""No real faces or names: orthogonal unit vectors stand in for reference data."""
from hashlib import blake2s
import struct
import unittest

import numpy as np

from auto_match import decode_faces, encode_faces, match_faces


A = (.10, .12, .16, .18)
B = (.56, .15, .16, .18)
E = np.eye(128, dtype=np.float32)


def vector(score, axis=1):
    return score*E[0] + np.sqrt(1-score**2)*E[axis]


def label(name, box):
    return dict(zip(("name","x","y","w","h"), (name,*box)))


class AutoMatchTest(unittest.TestCase):
    def test_small_face_requires_verification_from_original(self):
        small=(.2,.2,.032,.041)
        refs={"甲":[E[0]]}
        self.assertEqual(match_faces([(small,E[0])],refs,[],[]),[])
        self.assertEqual(match_faces([(small,E[0])],refs,[],[],verified_large={0}),
                         [dict(label("甲",small),automatic=True)])
        self.assertEqual(match_faces([(small,vector(.50))],refs,[],[],verified_large={0}),[])

    def test_single_reference_requires_more_evidence(self):
        one = [(A,E[0])]
        self.assertEqual(match_faces(one,{"甲":[vector(.58)]},[],[]), [])
        self.assertEqual(match_faces(one,{"甲":[vector(.58),vector(.58)]},[],[]), [])
        self.assertEqual(match_faces(one,{"甲":[vector(.58),vector(.25,2)]},[],[]), [])
        self.assertEqual(match_faces(one,{"甲":[vector(.53),vector(.50,2)]},[],[]), [])
        for refs in ([vector(.61)], [vector(.56),vector(.49,2)]):
            self.assertEqual(match_faces(one,{"甲":refs},[],[]), [dict(label("甲",A),automatic=True)])

    def test_bidirectional_margin_and_unique_name(self):
        self.assertEqual(match_faces([(A,E[0])], {"甲":[vector(.81)], "乙":[vector(.77,2)]}, [], []), [])
        both = [(A,vector(.89)),(B,vector(.87,2))]
        self.assertEqual(match_faces(both,{"甲":[E[0]]},[],[]), [])
        chosen = match_faces([(A,vector(.78)),(B,vector(.88,2))], {"甲":[E[0]]}, [], [])
        self.assertEqual(chosen,[dict(label("甲",B),automatic=True)])
        multi = match_faces([(A,E[0]),(B,E[1])], {"甲":[E[0]],"乙":[E[1]]}, [], [])
        self.assertEqual([r["name"] for r in multi],["甲","乙"])
        self.assertEqual(match_faces([(A,E[0]),(A,E[1])], {"甲":[E[0]],"乙":[E[1]]}, [], []), [])

    def test_respect_manual_and_rejected_boxes(self):
        one = [(A,E[0])]
        refs = {"甲":[E[0]]}
        near = (.11,.13,.16,.18)
        for mark in (label("甲",B), label("乙",near)):
            self.assertEqual(match_faces(one,refs,[mark],[]), [])
        self.assertEqual(match_faces(one,refs,[],[label("甲",near)]), [])
        self.assertTrue(match_faces(one,refs,[],[label("乙",A),label("甲",B)]))
        # A blocked best result must not promote the next-best name or face.
        self.assertEqual(match_faces(one,{"甲":[E[0]],"乙":[vector(.8)]},[],[label("甲",A)]), [])
        self.assertEqual(match_faces(one+[(B,vector(.8))],refs,[label("乙",A)],[]), [])

    def test_invalid_candidates_and_empty_inputs(self):
        refs = {"甲":[E[0]]}
        self.assertFalse(match_faces([],refs,[],[]))
        self.assertFalse(match_faces([(A,E[0])],{},[],[]))
        self.assertFalse(match_faces([((.1,.1,.02,.02),E[0])],refs,[],[]))
        self.assertFalse(match_faces([(A,E[0])],refs,[{}],[]))
        for bad in (E[0][:64],E[0]*0,np.full(128,np.nan)):
            self.assertFalse(match_faces([(A,bad)],refs,[],[]))
            with self.assertRaises(ValueError):
                encode_faces([(A,bad)])

    def test_binary_roundtrip_empty_and_nonempty(self):
        self.assertEqual(decode_faces(None),[])
        self.assertEqual(decode_faces(b""),[])
        self.assertEqual(decode_faces(encode_faces([])),[])
        initial = [(A,E[0]),(B,E[2])]
        blob = encode_faces(initial)
        self.assertLess(len(blob),1200)
        for raw in (blob,bytearray(blob),memoryview(blob)):
            items = decode_faces(raw)
            self.assertEqual(len(items),len(initial))
            for (box,vec),(exp_box,exp_vec) in zip(items,initial):
                self.assertEqual(box,exp_box)
                np.testing.assert_array_equal(vec,exp_vec)

    def test_bad_frames_do_not_load(self):
        data = encode_faces([(A,E[0])])
        for bad in (data[:-1],data+b"x",data[:8]+b"X"+data[9:],b"not an array",42,bytes(300000)):
            with self.assertRaises(ValueError):
                decode_faces(bad)
        # Correct checksums must not turn invalid rectangles or non-unit vectors into labels.
        for pos in (6,38):
            raw = bytearray(data[:-16])
            struct.pack_into("<d" if pos==6 else "<f",raw,pos,float("nan"))
            with self.assertRaises(ValueError):
                decode_faces(raw + blake2s(raw,digest_size=16).digest())
        with self.assertRaises(ValueError):
            encode_faces([((.9,.9,.4,.4),E[0])])


if __name__ == "__main__":
    unittest.main()
