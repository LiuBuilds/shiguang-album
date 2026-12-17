import unittest
from unittest.mock import Mock
import numpy as np
from search import plan

class SearchTest(unittest.TestCase):
    def setUp(self):
        self.people={"小禾":{1,2,3},"爸爸":{2,3,4},"禾":{4},"Joe":{5}}
        self.items=[]
        for i,month in enumerate(["2024-02","2024-05","2025-06","2024-01","2020-09"],1):
            vec=np.zeros(512,dtype="<f4")
            vec[int(i==1)]=1
            self.items.append(dict(id=i,path=f"IMG_{i}.jpg",taken=month+"-03 08:00:00",
                              vector=vec.tobytes(),category="美食饮品"))

    def test_person_year_then_meal(self):
        exact=plan("晓星在2024年吃饭",self.items,{"晓星":{1,2,3}})
        self.assertEqual((exact.names,exact.date,exact.scene),(["晓星"],"2024","吃饭"))
        self.assertEqual([i["id"] for i in exact.items],[1,2])
        query=plan("小禾 在2024年 吃饭的照片",self.items,self.people)
        self.assertEqual((query.names,query.date,query.scene),(["小禾"],"2024","吃饭"))
        engine=Mock()
        engine.query.return_value=np.eye(1,512,dtype=np.float32)[0]
        self.assertEqual([i["id"] for i in query.results(engine)],[2])
        engine.query.assert_called_once_with("人们正在餐桌旁吃饭")

    def test_reject_weak_and_relative_tail(self):
        from vision import rank
        v=np.eye(1,512,dtype=np.float32)[0]
        def with_scores(scores):
            return [dict(id=i,vector=(score*v).astype("<f4").tobytes()) for i,score in enumerate(scores)]
        self.assertEqual(rank(with_scores([.31,.36,.375]),v),[])
        self.assertEqual([r["id"] for r in rank(with_scores([.42,.41,.37,.385]),v)],[0,1])

    def test_person_year_city_meal_separated(self):
        engine=Mock()
        engine.query.return_value=np.eye(1,512,dtype=np.float32)[0]
        for item,lat,lon in zip(self.items,[22.54,22.54,22.30,None,22.54],
                                          [114.06,114.06,114.17,None,114.06]):
            item.update(latitude=lat,longitude=lon,taken="2023-04-02")
        other_year=dict(self.items[1],id=6,taken="2024-04-02")
        for text in ("晓星在2023年在深圳吃饭的照片", "**晓星 在 2023年 在 深圳市 吃饭的照片**",
                     "2023年深圳晓星吃饭", "晓星 2023 Shenzhen 吃饭"):
            query=plan(text,self.items+[other_year],{"晓星":{1,2,3,4,6}})
            self.assertEqual((query.date,query.city,query.scene),("2023","深圳","吃饭"))
            self.assertEqual([p["id"] for p in query.items],[1,2])
            result=query.evaluate(engine,Mock())
            self.assertEqual([p["id"] for p in result.items],[2])
            self.assertFalse(result.inferred)
            self.assertEqual(query.missing_gps,1)
            self.assertIn("深圳",result.note)

    def test_unknown_name_no_silent_fallback(self):
        item=dict(self.items[1],latitude=22.54,longitude=114.06,taken="2023-05")
        q=plan("晓星在2023年在深圳吃饭的照片",[item],{})
        result=q.evaluate(None,None)
        self.assertEqual(result.items,[])
        self.assertIn("标记",result.hint)
        self.assertEqual(result.alternatives,(("不限人物","2023 深圳 吃饭"),("不限地点","晓星 2023 吃饭")))

    def test_missing_labels_show_separate_candidates_only(self):
        from unittest.mock import patch
        engine=Mock()
        engine.query.return_value=np.eye(1,512,dtype=np.float32)[0]
        ref=dict(self.items[0],taken="2022-07")
        shot=dict(self.items[1],latitude=22.54,longitude=114.06,taken="2023-05")
        q=plan("晓星在2023年在深圳吃饭的照片",[ref,shot],{"晓星":{1}})
        catalog=Mock()
        catalog.manual_people.return_value={"晓星":{1}}
        with patch("person_search.candidates",return_value=([shot],"")) as match:
            r=q.evaluate(engine,catalog)
            self.assertTrue(r.inferred)
            self.assertEqual(match.call_args.args[:3],([shot],[ref],"晓星"))
            self.assertEqual(r.items,[shot])
            catalog.set_faces.assert_not_called()
        shot["vector"]=np.eye(1,512,1,dtype=np.float32)[0].tobytes()
        with patch("person_search.candidates") as match:
            self.assertFalse(q.evaluate(engine,catalog).items)
            match.assert_not_called()

    def test_multiple_people_and_dates(self):
        for text,expected in [("爸爸和小禾的合影",[2,3]),("2024年5月小禾和爸爸的照片",[2]),
                              ("小禾2024-02-03",[1]),("小禾 在 2020 年",[]),
                              ("小禾",[1,2,3]),("joe在2020年9月的照片",[5])]:
            query=plan(text,self.items,self.people)
            self.assertEqual([i["id"] for i in query.items],expected,text)

    def test_no_name_filter_on_unknown_or_scene(self):
        query=plan("海边玩耍的孩子",self.items,self.people)
        self.assertFalse(query.names)
        self.assertEqual(query.scene,"海边玩耍的孩子")
        self.assertEqual(plan("IMG_3",self.items,self.people).items,[self.items[2]])
        self.assertEqual(plan("美食饮品",self.items,self.people).scene,"")
