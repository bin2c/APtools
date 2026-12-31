"""Offline checks for the household planner, without game input."""
import json
from pathlib import Path
import sys
import unittest
from collections import Counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))
from homestead_plan import Pet, plan, JOBS, efficiency, assign, normalize_job, Shortlist
from homestead_dispatch import Session, shifted, more_rows, STEP, FIRST_Y
import numpy as np

DATA = json.loads((ROOT / "public/homestead-kibos.json").read_text("utf-8-sig"))
CURVE = {row["score"]:row for row in DATA["curve"]}


def pet(name, job, score, skill="", amount=0, size="小型"):
    return Pet(name,1,{job:score},{job:(skill,amount)} if skill else {},size)


def fixture():
    pets = [pet("矿"+str(i),"采矿",60+i) for i in range(5)]
    pets += [pet("照料最高","照料",95),pet("狩猎甲","照料",68,"狩猎直觉",5),
             pet("狩猎乙","照料",65,"狩猎先锋",10),pet("不合体型","照料",99,"促进孵化",20,"大型"),
             pet("树","伐木",74),pet("种植","耕作",64,"种植先锋",5),
             pet("高分","耕作",80),pet("水","浇水",62),pet("元素","元素",72)]
    pets += [pet("同名","照料",66,"促进孵化",3) for _ in range(3)]
    return {j:[dict(pet=p, row=i,x=142) for i,p in enumerate(pets) if j in p.scores] for j in JOBS}


class Tests(unittest.TestCase):
    def test_all(self):
        chosen = plan(DATA,fixture())
        self.assertEqual(Counter(x["job"] for x in chosen if x["pet"]),dict(zip(JOBS,[5,5,1,2,1,1])))
        self.assertEqual([x["pet"].name for x in chosen[5:10]],["不合体型","狩猎乙","同名","同名","同名"])
        self.assertEqual(chosen[11]["pet"].name,"高分")
        self.assertEqual(chosen[12]["pet"].name,"种植")

    def test_job_groups(self):
        self.assertEqual(normalize_job("种植"), "耕作")
        for label in ("牧场","投食点","孵化"):
            self.assertEqual(normalize_job(label), "照料")
        chosen = plan(DATA, fixture())
        self.assertEqual([r["role"] for r in chosen if r["job"]=="照料"],
                         ["牧场","投食点","孵化","孵化","孵化"])
        self.assertEqual([r["role"] for r in chosen if r["job"]=="耕作"],["最高分","技能位"])
        p = pet("甲","照料",66,"狩猎先锋",10)
        self.assertAlmostEqual(efficiency(CURVE,p,"照料","投食点"),
                               efficiency(CURVE,p,"照料","牧场") / .9)

    def test_missing(self):
        roster=fixture()
        roster["照料"].pop()
        self.assertEqual([x["role"] for x in plan(DATA,roster) if not x["pet"]],["孵化"])
        self.assertFalse(any(x["pet"] for x in plan(DATA,{})))

    def test_cross_filter(self):
        roster=fixture()
        multi=Pet("双工种",2,{"浇水":98,"采矿":99},{},"小型")
        for j in multi.scores:
            roster[j].append(dict(pet=multi,x=334,row=0))
        self.assertEqual(sum(x["pet"]==multi for x in plan(DATA,roster)),1)
        self.assertEqual(assign([[8,7],[8,-1]]),{0:1,1:0})

    def test_bonus(self):
        p=pet("甲","照料",66)
        self.assertAlmostEqual(efficiency(CURVE,p,"照料","孵化"),2.57,places=2)
        self.assertAlmostEqual(efficiency(CURVE,p,"照料","牧场"),1.27,places=2)
        p=pet("乙","采矿",66,"小胃口的好帮手",10)
        self.assertAlmostEqual(efficiency(CURVE,p,"采矿","采矿"),1.27,places=2)
        self.assertAlmostEqual(efficiency(CURVE,pet("丙","耕作",66),"耕作","最高分"),1.1354)

    def test_no_blind_retry(self):
        s=Session.__new__(Session)
        s.expected=(2,32)
        s.frame=lambda _:None
        s.reader=type("Reader",(),{"count":lambda self,f:(2,32)})()
        with self.assertRaises(RuntimeError):
            s.transition(1)

    def test_changed_pet(self):
        s=Session.__new__(Session)
        s.pages=lambda j:[(0,0,0)]
        s.hover=lambda *args:(pet("错误","采矿",82),None)
        s.verify=lambda f:None
        s.input=lambda *args:self.fail("wrong pet clicked")
        with self.assertRaises(RuntimeError):
            s.apply("采矿",[fixture()["采矿"][0]])



class ResolutionTests(unittest.TestCase):
    def test_normalized_clicks_and_scroll(self):
        from homestead_dispatch import GameView
        for w,h in [(1280,720),(1366,768),(1600,900),(1920,1080),(2560,1440),(3840,2160),
                    (1920,1200),(2560,1080),(3440,1440)]:
            with self.subTest(size=(w,h)):
                f=np.zeros((h,w,3),np.uint8)
                width,height=min(w,round(h*16/9)),min(h,round(w*9/16))
                x,y=(w-width)//2,(h-height)//2
                f[y:y+height,x:x+width]=95
                view=GameView.detect(f)
                rect=(-2010,80,w,h)
                px,py=view.point(rect,1769,469)
                u,v=px-rect[0],py-rect[1]
                f[v-4:v+5,u-4:u+5]=255
                self.assertGreater(view.normalize(f)[469,1769].mean(),220)
                self.assertAlmostEqual(view.point(rect,0,770)[1]-view.point(rect,0,0)[1],
                                       height*770/1440,delta=1)

    def test_uncalibrated_wide_layout(self):
        from homestead_dispatch import GameView
        with self.assertRaises(RuntimeError):
            GameView.detect(np.full((1080,2560,3),95,np.uint8))


class ScrollTests(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(123)
        self.grid = rng.integers(0,256,(2200,810,3),dtype=np.uint8)
        self.grid[1745:]=155
        self.s=Session.__new__(Session)
        self.s.select=lambda job:self.view(0)
        self.s.move=self.s.verify=self.s.input=self.s.report=lambda *args:None
        self.s.drag_grid=lambda:None

    def view(self,offset):
        return self.grid[offset:offset+1440]

    def test_large_page_and_overlap_recovery(self):
        s=self.s
        rng=np.random.default_rng(13)
        self.grid=rng.integers(0,256,(2600,810,3),dtype=np.uint8)
        clicks=[]
        s.input=lambda *args:clicks.append(args[-1])
        s.settled=lambda:self.view(785)
        self.assertEqual(s.advance(self.view(0),0,5),785)
        self.assertEqual(clicks,[-6])
        frames=iter([self.view(978),self.view(489)])
        s.settled=lambda:next(frames)
        self.assertEqual(s.advance(self.view(0),0,5),489)
        self.assertEqual(clicks[-2:],[-6,3])

    def test_missed_wheel_and_tail(self):
        s=self.s
        s.frame=lambda *args:self.view(0)
        frames=iter([self.view(0),self.view(0),self.view(497)])
        s.settled=lambda:next(frames)
        self.assertEqual(s.advance(self.view(0),0,5),497)
        self.assertTrue(more_rows(self.view(0),0,5))
        s.settled=lambda:self.view(0)
        with self.assertRaisesRegex(RuntimeError,"扫描不完整"):
            s.advance(self.view(0),0,5)
        self.assertEqual(shifted(self.view(0),self.view(5)),0)

    def test_pages_and_relocate(self):
        s=self.s
        def reset():
            self.pos=0
            self.moves=iter([96,497,545,545,545,545])
        reset()
        def settled():
            self.pos=next(self.moves)
            return self.view(self.pos)
        s.settled=settled
        s.frame=lambda *args:self.view(self.pos)
        def hover(job,x,y):
            row=round((self.pos+y-FIRST_Y)/STEP)
            return pet(f"{row}/{x}",job,40+row),self.view(self.pos)
        s.hover=hover
        found,missing=s.scan("采矿")
        self.assertEqual(missing,0)
        self.assertEqual(len(found),32)
        self.assertEqual(len({(r["row"],r["x"]) for r in found}),32)
        chosen=plan(DATA,{"采矿":found})
        target=next(r for r in chosen if r.get("row")==7)
        reset()
        s.expected=(0,32)
        s.transition=lambda n:None
        clicks=[]
        s.input=lambda *args:clicks.append(args)
        s.apply("采矿",[target])
        self.assertEqual(clicks[-1],(target["x"],round(FIRST_Y+7*STEP-self.pos)))



class FastTests(unittest.TestCase):
    def test_skip_tail_without_more_hovers(self):
        s=Session.__new__(Session)
        def pages(job):
            yield 0,0,0
            self.fail("unnecessary scroll")
        s.pages=pages
        s.report=lambda *args:None
        s.hover=lambda job,x,y:(pet(str((x,y)),job,80,"采矿先锋",10),None)
        found,miss=s.scan("采矿",DATA)
        self.assertEqual((len(found),miss),(5,0))

    def test_stronger_skill(self):
        q=Shortlist(DATA,"采矿")
        for i in range(5):
            self.assertFalse(q.add(pet(str(i),"采矿",75)))
        self.assertFalse(q.add(pet("后排","采矿",74,"采矿先锋",10)))
        self.assertFalse(q.add(pet("低分","采矿",20)))
        for score in (19,18,17):
            self.assertFalse(q.add(pet("先锋","采矿",score,"采矿先锋",10)))
        self.assertTrue(q.add(pet("最后","采矿",16,"采矿先锋",10)))

    def test_missing_specialist(self):
        q=Shortlist(DATA,"照料")
        for i in range(7):
            self.assertFalse(q.add(pet(str(i),"照料",80-i)))
        self.assertFalse(q.add(pet("猎","照料",70,"狩猎先锋",10)))
        for i in range(2):
            self.assertFalse(q.add(pet(str(i),"照料",70,"促进孵化",10)))
        self.assertTrue(q.add(pet("第三只","照料",70,"促进孵化",10)))

    def test_shared_and_unsorted(self):
        q=Shortlist(DATA,"浇水")
        self.assertTrue(q.add(Pet("双工种",1,{"浇水":80,"元素":90},{"浇水":("浇水先锋",10)},"小型")))
        self.assertTrue(q.add(pet("替补","浇水",80,"浇水先锋",10)))
        for scores,bonus in [([61,65],0),([60,59],12)]:
            q=Shortlist(DATA,"采矿")
            for score in scores:
                self.assertFalse(q.add(pet("甲","采矿",score,"采矿先锋",bonus)))
            self.assertTrue(q.fallback)

    def test_resume_only_for_real_conflict(self):
        shared=Pet("双工种",1,{"浇水":80,"元素":90},{"浇水":("浇水先锋",10)},"小型")
        slots=[("浇水","浇水"),("元素","元素")]
        q=Shortlist(DATA,"浇水",slots)
        self.assertTrue(q.add(shared))
        bounds={slots[0]:q.ceiling["浇水",80]}
        records={"浇水":[dict(pet=shared)],"元素":[dict(pet=shared)]}
        self.assertEqual(plan(DATA,records,slots,bounds),{"浇水"})
        records["元素"]=[dict(pet=pet("独立","元素",90))]
        self.assertEqual(plan(DATA,records,slots,bounds),set())

    def test_fast_matches_full(self):
        import random
        rng=random.Random(182)
        for job,skills in [("采矿",["采矿先锋","采矿直觉",""]),("照料",["促进孵化","狩猎先锋","狩猎直觉",""]),("耕作",["种植先锋",""])]:
            for _ in range(20):
                q=Shortlist(DATA,job)
                records=[dict(pet=pet(str(i),job,95-i,rng.choice(skills),rng.choice([3,5,10])))
                         for i in range(70)]
                end=next((i for i,r in enumerate(records,1) if q.add(r["pet"])),len(records))
                def result(rs):
                    return sorted((r["role"],r["rate"]) for r in plan(DATA,{job:rs}) if r["pet"])
                self.assertEqual(result(records[:end]),result(records))
                if job=="采矿":
                    qualified=[i for i,r in enumerate(records,1) if r["pet"].talents.get(job)==("采矿先锋",10)]
                    self.assertEqual(end,qualified[4] if len(qualified)>=5 else len(records))
                else:
                    self.assertLess(end,len(records))


class HouseholdOrder(unittest.TestCase):
    def test_thin_counter(self):
        from homestead_dispatch import Reader
        r=Reader.__new__(Reader)
        f=np.zeros((400,2300,3),np.uint8)
        r.texts=lambda f,boxes:["劳作管理"]+["../32"]*(len(boxes)-1)
        f[371:387,2245:2251]=255
        self.assertEqual(r.count(f),(1,32))
        f[371:387,2231:2237]=255
        self.assertEqual(r.count(f),(11,32))
        f[:]=0
        self.assertIsNone(r.count(f))

    def test_resume_after_focus(self):
        from homestead_dispatch import FocusLost,clear_verified
        from unittest.mock import Mock
        s=Mock(expected=(2,32))
        s.clear.side_effect=[FocusLost(),None]
        s.frame.side_effect=[FocusLost(),"blur","first","confirmed","zero"]
        s.reader.count.side_effect=[None,(1,32),(1,32)]
        s.verify.return_value=(0,32)
        self.assertEqual(clear_verified(s,"before"),(0,32))
        self.assertEqual(s.clear.call_args.args,("confirmed",))

    def test_skipped_ocr_frame(self):
        from unittest.mock import Mock
        s=Mock(expected=(4,32))
        s.reader.count.side_effect=[None,(4,32),(2,32),(2,32)]
        Session.transition(s,-1)
        self.assertEqual(s.expected,(2,32))

    def test_withdraw_retry_requires_same_button(self):
        from unittest.mock import Mock,patch
        from homestead_dispatch import Session,CountUnchanged
        for count,buttons,clicks in [(4,[(1769,469)],2),(3,[],1),(4,[],1)]:
            s=Mock(expected=(4,32))
            s.reader.count.return_value=(count,32)
            s.transition.side_effect=[CountUnchanged(),"ok"]
            with patch("homestead_dispatch.minus_buttons",return_value=buttons):
                if count==4 and not buttons:
                    with self.assertRaises(RuntimeError):
                        Session.withdraw_one(s,1769,469)
                else:
                    Session.withdraw_one(s,1769,469)
            self.assertEqual(s.input.call_count,clicks)

    def test_withdraw_scroll_until_zero(self):
        from unittest.mock import Mock,patch
        from homestead_dispatch import Session
        import numpy as np
        f=np.zeros((1440,2560,3),np.uint8)
        s=Mock(expected=(2,32))
        s.frame.return_value=f
        def transition(delta):
            s.expected=(s.expected[0]+delta,32)
            return f
        s.transition.side_effect=transition
        s.withdraw_one.side_effect=lambda x,y: Session.withdraw_one(s,x,y)
        with patch("homestead_dispatch.minus_buttons",side_effect=[
                [],[(1769,790)],[],[(1957,790)],[]]):
            Session.clear(s,f)
        self.assertEqual(s.expected,(0,32))
        self.assertEqual([c.args for c in s.input.call_args_list],
            [(2010,760,-2),(1769,790),(2010,760,-2),(1957,790)])

    def test_withdraw_missing_buttons_never_success(self):
        from unittest.mock import Mock,patch
        from homestead_dispatch import Session
        import numpy as np
        f=np.zeros((1440,2560,3),np.uint8)
        s=Mock(expected=(1,32))
        s.frame.return_value=f
        with patch("homestead_dispatch.minus_buttons",return_value=[]):
            with self.assertRaisesRegex(RuntimeError,"仍有 1/32"):
                Session.clear(s,f)
        self.assertTrue(any(c.args[-1]>0 for c in s.input.call_args_list))
        s.transition.assert_not_called()

    def test_real_altar_ranking(self):
        options=[pet("水岩灵","元素",79,"水元素能手",3),
                 pet("水岩卫","元素",79,"水元素能手",10),
                 pet("水岩灵","元素",77,"提炼天性",2)]
        chosen=plan(DATA,{"元素":[dict(pet=p) for p in options]},[("元素","元素")])
        self.assertIs(chosen[0]["pet"],options[1])
        self.assertAlmostEqual(chosen[0]["rate"],1.4702,places=4)
        self.assertEqual(efficiency(CURVE,options[2],"元素","元素"),
                         efficiency(CURVE,pet("甲","元素",77),"元素","元素"))

    def test_same_score_different_miners(self):
        from homestead_buildings import already_used
        rng=np.random.default_rng(7)
        icons=rng.integers(0,255,(2,59,64),dtype=np.uint8)
        key=("采矿",69,("采矿先锋",10))
        self.assertTrue(already_used({key:[icons[0]]},key,icons[0]))
        self.assertFalse(already_used({key:[icons[0]]},key,icons[1]))

    def test_skill_check(self):
        from homestead_buildings import read_target
        from unittest.mock import Mock
        for bonus in (3,10):
            s=Mock()
            s.reader.texts.side_effect=[["精确派驻","工种评分79"],["水元素能手"],[f"水元素产物{bonus}%概率翻倍"],[]]
            target=dict(job="元素",pet=pet("水岩卫","元素",79,"水元素能手",10))
            self.assertEqual(read_target(s,None,target),"精确派驻" if bonus==10 else "")

    def test_three_hatch_workers(self):
        from homestead_buildings import quotas
        records=[dict(pet=pet(name,"照料",score,skill,value)) for name,score,skill,value in [
            ("小星喵",84,"狩猎直觉",3),("落星猫",82,"狩猎先锋",10),
            ("落星猫",82,"促进孵化",900),("小星喵",80,"促进孵化",1350),
            ("摩空球",79,"促进孵化",1350),("摩空球",79,"狩猎先锋",10),
            ("小星喵",70,"促进孵化",1800)]]
        for n in (1,2,3):
            slots=quotas({"孵化":n,"投食点":1},True,False)
            picks=plan(DATA,{"照料":records},slots)
            self.assertEqual(len({id(v["pet"]) for v in picks}),n+2)
            self.assertEqual(next(v["pet"].scores["照料"] for v in picks if v["role"]=="牧场"),84)
            hunter=next(v["pet"] for v in picks if v["role"]=="投食点")
            self.assertEqual((hunter.scores["照料"],hunter.talents["照料"]),(82,("狩猎先锋",10)))
            hatch=[v["pet"] for v in picks if v["role"]=="孵化"]
            self.assertEqual(sorted([v.scores["照料"] for v in hatch],reverse=True),[82,80,79][:n])
            self.assertTrue(all(v.talents["照料"][0]=="促进孵化" for v in hatch))

    def test_three_separate_hatch_visits(self):
        from unittest.mock import Mock,patch
        import homestead_buildings as buildings
        s=Mock()
        places=[("孵化",col,432) for col in range(3)]
        ready=[dict(job="照料",role="孵化",pet=pet(name,"照料",score,"促进孵化",sec))
               for name,score,sec in [("落星猫",82,900),("小星喵",80,1350),("摩空球",79,1350)]]
        found=[(*place,432,None) for place in places]
        with patch.object(buildings,"grid",return_value=(None,False,False)), \
             patch.object(buildings,"walk",return_value=found), \
             patch.object(buildings,"shift",return_value=0), \
             patch.object(buildings,"station",return_value=True) as station:
            self.assertEqual(list(buildings.place(s,places,ready)),["孵化"]*3)
            self.assertEqual([call.args for call in s.input.call_args_list],
                             [(404,432),(868,432),(1332,432)])
            self.assertEqual([call.args[1]["pet"].name for call in station.call_args_list],
                             ["落星猫","小星喵","摩空球"])

    def test_feeding_station(self):
        from homestead_buildings import matches_building,LABEL
        for name in ("投食点","投食物点"):
            self.assertTrue(matches_building(LABEL["投食点"],"～"+name+"的派驻～"))
            self.assertEqual(normalize_job(name),"照料")
        for skill in ("狩猎直觉","狩猎先锋"):
            options=[pet("猎手","照料",79,skill,10),pet("高分","照料",84,"促进孵化",900)]
            picks=plan(DATA,{"照料":[dict(pet=p) for p in options]},[("照料","投食点")])
            self.assertEqual(picks[0]["pet"].name,"猎手")

    def test_pioneer_priority(self):
        for job,skill in [("伐木","采伐先锋"),("采矿","采矿先锋")]:
            roster=[pet("无技能",job,95),pet("二级",job,92,skill,5),pet("三级",job,63,skill,10)]
            chosen=plan(DATA,{job:[dict(pet=p) for p in roster]},[(job,job)])
            self.assertEqual(chosen[0]["pet"].name,"三级")

    def test_shifted_worker(self):
        from homestead_buildings import same_portrait
        rng=np.random.default_rng(12)
        icon=rng.integers(0,255,(59,64),dtype=np.uint8)
        self.assertTrue(same_portrait(icon,np.roll(icon,4,axis=0)))
        self.assertFalse(same_portrait(icon,rng.integers(0,255,icon.shape,dtype=np.uint8)))

    def test_recheck_duplicate_slots(self):
        from unittest.mock import Mock,patch
        import homestead_buildings as b
        s=Mock()
        places=[("采矿",col,700) for col in (2,3)]
        ready=[dict(job="采矿",role="采矿",pet=pet(name,"采矿",69,"采矿先锋",10))
               for name in ("蓝宝刺","雷咚咚")]
        with patch.object(b,"grid",return_value=(None,False,False)), \
             patch.object(b,"walk",return_value=[(*place,700,None) for place in places]), \
             patch.object(b,"shift",return_value=0), \
             patch.object(b,"station",side_effect=[True,True,False,True]):
            self.assertEqual(list(b.place(s,places,ready)),["采矿"])
            self.assertEqual(s.input.call_count,4)

    def test_same_score_miner_identity(self):
        from homestead_buildings import MINER_REFS,identity_ok
        from unittest.mock import Mock
        for name,icon in MINER_REFS.items():
            target=dict(job="采矿",pet=pet(name,"采矿",69,"采矿先锋",10))
            self.assertTrue(identity_ok(Mock(),target,np.roll(icon,3,axis=1)))
            other=next(v for n,v in MINER_REFS.items() if n!=name)
            self.assertFalse(identity_ok(Mock(),target,other))
            self.assertFalse(identity_ok(Mock(),target,None))

    def test_altar_only(self):
        from homestead_buildings import matches_building,LABEL
        for name in ("元素祭坛","元素祭场","～元素祭坛的派驻～"):
            self.assertTrue(matches_building(LABEL["元素"],name))
        for name in ("元素石炉","元素石炉的派驻","元素"):
            self.assertFalse(matches_building(LABEL["元素"],name))

    def test_quotas(self):
        from homestead_buildings import quotas, LABEL
        from homestead_plan import SLOTS
        self.assertEqual(quotas(dict.fromkeys(LABEL,9),True,True),SLOTS)
        slots=quotas({"采矿":2,"孵化":1},False,False)
        self.assertEqual(slots,[("采矿","采矿")]*2+[("照料","孵化")])
        self.assertEqual(len(plan(DATA,{},slots)),3)
        self.assertEqual(len(Shortlist(DATA,"采矿",slots).roles),2)

    def test_order(self):
        from unittest.mock import Mock,patch
        from homestead_dispatch import prepare
        for preview,count in [(True,5),(False,0),(False,1)]:
            s=Mock(expected=(5,32))
            steps=[]
            s.enter.side_effect=lambda: steps.append("enter")
            s.clear.side_effect=lambda f: steps.append("clear")
            s.verify.side_effect=lambda f: (steps.append("verify") or (count,32))
            with patch("homestead_buildings.discover",side_effect=lambda s: steps.append("scan") or ([],[])):
                if count==1:
                    with self.assertRaises(RuntimeError):
                        prepare(s,preview,{},lambda:None)
                    self.assertNotIn("scan",steps)
                else:
                    prepare(s,preview,{},lambda:None)
                    self.assertEqual(steps,([] if preview else ["enter","clear","verify"])+["scan","enter"])


if __name__=="__main__":
    unittest.main()
