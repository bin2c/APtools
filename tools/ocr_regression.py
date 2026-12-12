"""Run with the portable interpreter. Does not interact with the game."""
from pathlib import Path
from threading import Event
import sys
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine/kibo_loop"))
from kibo import KiboGame
from loop import AfterInputTimeout
from roster import Inventory
import kibo_codex_scanner as codex
from concurrent.futures import ThreadPoolExecutor
from PIL import Image
from ocr_core import read_crop, batch_texts
from homestead_dispatch import Reader
from kibo_codex_scanner import parse_star_bond_bar, read_star_bond
from resource_updater import parse_stamina, BoxOcrWorker
from stamina_watcher import parse_stamina_from_text
import gacha_ocr_scanner as g


class Recognition(unittest.TestCase):
    def test_bundled_reader(self):
        from PIL import Image, ImageDraw, ImageFont
        reader = Reader({"kibos": []})
        font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 32)
        image = Image.new("RGB", (230, 52), "white")
        ImageDraw.Draw(image).text((6, 0), "采矿先锋 79", font=font, fill="black")
        for height in (24, 36, 52):
            frame = cv2.resize(np.array(image), (round(230*height/52), height))
            words = reader.texts(frame, [(-5,0,2,2),(0,0,frame.shape[1],height)])
            self.assertEqual(words[0], "")
            self.assertEqual("".join(words[1].split()), "采矿先锋79")

    def test_conflict(self):
        frame = np.zeros((48, 100, 3), np.uint8)
        frame[10:30] = 180
        rec = Mock(side_effect=[([("11",.64)],0), ([("1",.66)],0)])
        self.assertEqual(batch_texts(rec, frame, [(0,0,100,48)]), [""])

    def test_native(self):
        worker = BoxOcrWorker()
        try:
            img = np.full((60,150,3), 255, np.uint8)
            cv2.putText(img,"79",(16,47),cv2.FONT_HERSHEY_SIMPLEX,1.6,(0,0,0),3)
            self.assertIn("79",worker.recognize(img)["text"].replace(" ",""))
            print("Box backend:", "rapid" if worker._rapid else "WinRT", "fallback:", bool(worker._fallback))
        finally:
            worker.close()

    def test_boxes(self):
        def detect(img):
            h,w = img.shape[:2]
            box = dict(x=w/2,y=h/2,w=w/4,h=h/4)
            return [dict(**box,words=[box],text="79")]
        image = np.zeros((23,85,3),np.uint8)
        line = read_crop(image, 2.37, detect)[0]
        self.assertAlmostEqual(line["x"],42.5)
        self.assertAlmostEqual(line["words"][0]["h"],5.75)
        self.assertEqual(read_crop(image[:0],1,detect),[])

    def test_separate_columns(self):
        def detect(img):
            return [dict(text="7",x=3,y=2,w=14,h=20),dict(text="9",x=60,y=2,w=14,h=20)]
        self.assertEqual(len(read_crop(np.zeros((60,90,3),np.uint8),1,detect)),2)

    def test_stamina(self):
        for raw, expected in [("１８６／３００",186),("O/3OO",0),("12/300 19/300",None),("1/3000",None)]:
            self.assertEqual(parse_stamina(raw),expected)
            self.assertEqual((parse_stamina_from_text(raw) or (None,))[0],expected)

    def test_bond(self):
        green = np.full((40,320,3),(0,255,0),np.uint8)
        for raw, expected in [("",None),("还可获取９次",None),("还可获取２次奖励",3),
                              ("６／５",None),("2/50",None),("已全部领取",5)]:
            self.assertEqual(parse_star_bond_bar(raw,green)[0],expected)
        for values, expected in [(["1/5","2/5","2/5"],2),(["","1/5","2/5"],None)]:
            worker = Mock()
            worker.recognize.side_effect = [{"text":v} for v in values]
            self.assertEqual(read_star_bond(worker,green,1)[0],expected)

    def test_skill_unknown(self):
        row = np.zeros((42, 200, 3),np.uint8)
        self.assertIsNone(codex.parse_skill_mission("主动战斗技能10次","等级3/10",row)[0])
        self.assertEqual(codex.parse_skill_mission("0/10","",row)[0],0)
        self.assertEqual(codex.parse_skill_mission("","主动战斗技能 24/50",row)[0],24)

    def test_codex_revisit(self):
        for gap in ("missed", "uncertain", "persistent"):
            events = []
            stop = Event()
            panel = object()
            read = Mock(side_effect=([None, None, (2, "NO.2乙")] if gap == "missed" else
                                     [(2, "NO.2乙"),(3, "NO.2乙")]))
            def detail(frame, *args, **kwargs):
                return dict(unlocked=True, codexNo="NO.1" if frame==1 else "NO.2",
                            skillCasts=3, targetCasts=50, starBondTarget=5,
                            starBondCount=None if (frame==2 and gap!="missed") or
                            (frame==3 and gap=="persistent") else 3)
            with patch.multiple(codex, _catalog_codes=lambda:["NO.1","NO.2"],
                    _panel_page=lambda _:0, _wait_panel=lambda *a:(0,panel),
                    _open_panel=lambda *a:(0,panel), _row_size=lambda p,r:2,
                    _select_row=lambda *a:((1,"NO.1甲",.2),None),
                    _read_changed_card=read, _check_focus=lambda *a:(0,0,1280,720),
                    click_client=Mock(), _tap_card=Mock(), inspect_detail_frame=detail,
                    _log=Mock(), emit=events.append, PANEL_PAGES=1, ROW_ORDER=(0,)), ThreadPoolExecutor(1) as pool:
                codex._walk_strip(None,None,0,None,"current_view",260,set(),stop,[],pool,None)
            self.assertEqual(events[-1]["verified"],gap!="persistent",events)
            self.assertEqual([e.get("slot") for e in events if e["type"]=="item"],
                             [0,None if gap=="persistent" else 1])

    def test_popup(self):
        popup = {"圜影遗响提示","遗响图标"}
        battle = {"战斗界面"}
        ready = {"奇波候选栏","开始挑战"}
        for frames, count in [([battle]*2,0), ([popup]*2+[battle]*2,1), ([popup]*4+[battle]*2,2)]:
            desktop, book = Mock(), Mock()
            desktop.capture.side_effect = frames
            book.matches.side_effect = lambda f,a:a in f
            with patch("kibo.time.monotonic",side_effect=range(100)):
                KiboGame(desktop,book).wait_for_entry(30,dismiss=True)
            self.assertEqual(desktop.click.call_count,count)
        desktop.capture.side_effect = [ready]*2
        desktop.click.reset_mock()
        with self.assertRaises(AfterInputTimeout):
            KiboGame(desktop,book).wait_for_entry(1,dismiss=True)
        desktop.click.assert_not_called()

    def test_roster_retry(self):
        inv = Inventory.__new__(Inventory)
        inv._ocr_cache = {}
        inv._pending_names, inv._completed_names = {"小芽狐"},set()
        inv._ocr = Mock()
        inv._ocr.recognize.side_effect = [{"text":v} for v in ("","小芽","小芽狐")]
        card = Mock(x=100,y=100,label_y=150)
        frame = Image.new("RGB",(250,250))
        self.assertEqual(inv._ocr_card_name(frame,card),"")
        self.assertEqual(inv._ocr_card_name(frame,card),"小芽狐")

    def scan(self, reads, counter):
        events = []
        cap = Mock()
        # initial edge, forward transition + settle, edge, verify, back + settle
        cap.wait_frame.side_effect = [1,2,2,2,2,1,1,1,1,1,1]
        with patch.multiple(g, HISTORY_POOLS=[(1,"测试",0)], emit=events.append,
                ensure_foreground=lambda *a,**k: False if k else True,
                _open_history=lambda *a:1, selected_history_pool=lambda f:1,
                history_page_changed=lambda f,old:True,
                page_signature=lambda f:(None,np.array([[counter*f]],np.uint8)),
                arrow_enabled=lambda f,x:(f==1) == (x>.5),
                read_history_rows=Mock(side_effect=reads)), patch.object(g.time,"sleep"):
            g.scan_all_history_pools(1,cap,None,{}, "uid",Event(),5)
        return events

    def test_stale_capture(self):
        cap = g.ContinuousWindowCapture.__new__(g.ContinuousWindowCapture)
        cap.latest = (10,np.zeros((40,40,3),np.uint8))
        cap.hwnd, cap.content_only = 1,False
        with patch.object(g.time,"monotonic",side_effect=[10,10,14]), patch.object(g.time,"sleep"):
            self.assertIsNone(cap.wait_frame(timeout=2,after=10))

    def test_conflicting_pages(self):
        old = [{"recordId":"old"}]
        reads = [[{"recordId":str(i)}]*5 for i in range(4)]
        events = self.scan([old,old]+reads,10)
        self.assertEqual(events[-1]["type"],"error")
        self.assertFalse(any(e["type"]=="records" for e in events))

    def test_identical_rewards(self):
        row = lambda: {"recordId":"same","pulledAtUnix":60}
        events = self.scan([[row() for _ in range(5)] for _ in range(4)], 10)
        self.assertEqual(events[-1]["type"],"done",events)
        self.assertEqual([r["rewardIndex"] for r in events[-2]["records"]],list(range(10)))

    def test_reverse_order(self):
        old = [{"recordId":"old"}]
        new = [{"recordId":str(i)} for i in range(5)]
        events = self.scan([old,old,new,new],10)
        self.assertEqual([r["recordId"] for r in events[-2]["records"]],
                         ["old","4","3","2","1","0"])

    def test_partial_middle(self):
        old = [{"recordId":"old"}]
        incomplete = [{"recordId":str(i)} for i in range(4)]
        events = self.scan([old,old]+[incomplete]*4,10)
        self.assertEqual(events[-1]["type"],"error")
        self.assertNotIn("records",[e["type"] for e in events])

    def test_empty_last(self):
        events = self.scan([[{"recordId":"a"}]*5,[],[],[],[]], 10)
        self.assertEqual(events[-1]["type"],"error")
        self.assertFalse(any(e["type"]=="records" for e in events))


if __name__ == "__main__":
    unittest.main()
