"""Read production buildings, then visit each station in game order."""
import base64
import re
from collections import Counter
import cv2
import numpy as np
from homestead_patterns import MARKS, NUMBER, HATCH_TITLE, DISPATCH_PLUS, FARM_STATUS, MINER_MARKS
NUMBER_MARK = cv2.imdecode(np.frombuffer(base64.b64decode(NUMBER),np.uint8),0)
from homestead_plan import SLOTS

TILES = {k: cv2.imdecode(np.frombuffer(base64.b64decode(v), np.uint8), 0)
         for k,v in MARKS.items()}
LABEL = {"采矿":"矿场", "伐木":"林果园", "孵化":"孵化", "元素":"元素祭场", "投食点":"投食点"}
FARM = {"技能位":510, "浇水":690, "最高分":875}


def matches_building(label,text):
    if label=="投食点":
        return "投食点" in text or "投食物点" in text
    if label=="元素祭场":
        return "石炉" not in text and ("元素祭坛" in text or "元素祭场" in text)
    if label=="林果园":
        return "林果园" in text or "伐木" in text or "林场" in text
    if label=="锻造台":
        return "锻造" in text or "铁匠" in text
    return label in text


def small(f):
    return cv2.resize(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), (1280,720), interpolation=cv2.INTER_AREA)


def idle_labels(f,g,reader):
    # Idle tiles show a building number and name instead of a production bubble.
    candidates=[]
    for col,x in enumerate((404,868,1332,1796)):
        left=x//2-66
        scores=cv2.matchTemplate(g[102:535,left:left+65],NUMBER_MARK,cv2.TM_CCOEFF_NORMED)
        maxima=cv2.dilate(scores,np.ones((40,20),np.uint8))
        for y,u in zip(*np.where((scores>.84)&(scores==maxima))):
            candidates.append((col,int(y)*2+384,((left+int(u))*2-3,int(y)*2+242,145,32)))
    if candidates:
        names=reader.texts(f,[c[2] for c in candidates])
        for (col,y,_),name in zip(candidates,names):
            for role,token in LABEL.items():
                if matches_building(token,name):
                    yield col,y,role
                    break


def buildings(f,reader=None):
    g = small(f)
    found = {}
    for col,x in enumerate((404,868,1332,1796)):
        area = g[107:606,x//2-45:x//2+34]
        for key,mark in TILES.items():
            role = key.rstrip("23")
            if role not in LABEL:
                continue
            scores = cv2.matchTemplate(area,mark,cv2.TM_CCOEFF_NORMED).max(axis=1)
            for i in np.where(scores >= .72)[0]:
                y = int(i*2+258)
                prev = next((p for p in found if p[0]==col and abs(y-p[1])<95),None)
                if prev:
                    if found[prev][0]>=scores[i]:
                        continue
                    del found[prev]
                found[col,y] = float(scores[i]),role
    if reader is not None:
        for col,y,role in idle_labels(f,g,reader):
            if not any(c==col and abs(py-y)<95 for c,py in found):
                found[col,y]=(1.,role)
        # 兜底全格 OCR：避免新版林果园等建筑图标/字色变化时被模板和 0.88 阈值漏检
        if hasattr(reader, "lines"):
            cols_x = (404, 868, 1332, 1796)
            for ln in reader.lines(f, (240, 200, 1760, 1020)):
                if ln.get("score", 0) < 0.55:
                    continue
                txt = ln["text"].replace(" ", "")
                for role, token in LABEL.items():
                    if matches_building(token, txt):
                        cx = float(ln["x"]) + float(ln["w"]) * 0.5
                        cy = int(round(float(ln["y"]) + float(ln["h"]) * 0.5))
                        col = min(range(len(cols_x)), key=lambda i: abs(cols_x[i] - cx))
                        if not any(c == col and abs(py - cy) < 110 for c, py in found):
                            found[col, cy] = (0.95, role)
                        break
    return sorted((y,col,r) for (col,y),(_,r) in found.items())


def shift(a,b):
    old,new = (small(f)[105:585,140:995] for f in (a,b))
    score = cv2.matchTemplate(new,old[-110:],cv2.TM_CCOEFF_NORMED)[:,0]
    if score[-1]>.96:
        return 0
    if score.max()<.69:
        raise RuntimeError("建筑列表滚动重叠不足，请重新预览")
    return int((len(score)-1-score.argmax())*2)


def require(s,f,title):
    got = s.reader.title(f) or ""
    if title not in got:
        raise RuntimeError(f"未识别到{title}（当前界面：{got or '未识别'}），停止操作")
    return f


def hub(s):
    f=s.frame(.6)
    cur = s.reader.title(f) or ""
    if "建筑管理" in cur or "劳作管理" in cur:
        s.input(2490,60)
        f=s.frame(1.6)
    return require(s,f,"家园中枢")


def grid(s):
    f=hub(s)
    entry,pasture,farm=s.reader.texts(f,[(210,927,155,59),(2140,1314,160,50),(1640,1314,155,50)])
    click_pt = (300, 964)
    if "建筑管理" not in entry:
        hit = s.reader.find_text(f, "建筑管理", (0, 650, 700, 650))
        if hit is None:
            hit = s.reader.find_text(f, "建筑管理", (0, 0, 2560, 1440))
        if hit is None:
            raise RuntimeError("找不到建筑管理")
        click_pt = (int(hit["x"] + hit["w"] / 2), int(hit["y"] + hit["h"] / 2))
    has_pasture = "牧场" in pasture or s.reader.find_text(f, "牧场", (1400, 1220, 1160, 220)) is not None
    has_farm = "耕作小屋" in farm or s.reader.find_text(f, "耕作小屋", (1400, 1220, 1160, 220)) is not None
    s.input(*click_pt)
    f=s.frame(1.5)
    for _ in range(8):
        if "建筑管理" in (s.reader.title(f) or ""):
            break
        f=s.frame(.3)
    f=require(s,f,"建筑管理")
    for _ in range(12):
        s.input(964,705,8)
        after=require(s,s.frame(.8),"建筑管理")
        if np.mean(cv2.absdiff(small(after)[125:560,180:990],small(f)[125:560,180:990]))<2:
            return after, has_pasture, has_farm
        f=after
    raise RuntimeError("建筑列表未能回到顶部")


def settled_grid(s):
    prior=s.frame(.28)
    for _ in range(8):
        current=s.frame(.12)
        a,b=(small(frame)[123:570,165:990] for frame in (prior,current))
        if cv2.absdiff(a,b).mean()<3:
            return require(s,current,"建筑管理")
        prior=current
    raise RuntimeError("建筑列表未稳定")


def walk(s,f,placing=False,detector=None):
    offset=still=0
    ticks=6
    seen=[]
    for _ in range(60):
        for y,col,role in (detector or buildings)(f,s.reader):
            pos=offset+y
            if any(c==col and abs(p-pos)<120 for c,p in seen):
                continue
            seen.append((col,pos))
            yield role,col,pos,y,f
            if placing:
                f=require(s,s.frame(.15),"建筑管理")
        s.input(964,705,-ticks)
        after=settled_grid(s)
        try:
            d=shift(f,after)
        except RuntimeError:
            if ticks<=1:
                raise
            s.input(964,705,ticks//2)
            ticks-=ticks//2
            after=settled_grid(s)
            d=shift(f,after)
        if d>=10:
            ticks=max(1,min(10,ticks+2,round(705*ticks/d)))
        still=still+1 if d<10 else 0
        if still>=2:
            return
        offset+=d
        f=after
    raise RuntimeError("未确认建筑列表底部")


def quotas(counts,pasture,farm):
    available=Counter(counts)
    available["牧场"]=int(pasture)
    for role in FARM:
        available[role]=int(farm)
    # 保证至少选出 1 个伐木位（看技能）与 1 个锻造位（纯最高分），不受建筑列表改版或锻造台不入产线表影响
    available["伐木"]=max(1, available["伐木"])
    available["锻造"]=1
    slots=[]
    for job,role in SLOTS:
        if available[role]>0:
            slots.append((job,role))
            available[role]-=1
    # Keep the established priorities, then fill unused capacity from actual buildings.
    for job,role in dict.fromkeys(SLOTS):
        extra = min(max(0,available[role]), len(SLOTS)-len(slots))
        slots.extend([(job,role)]*extra)
    return slots


def discover(s):
    f,pasture,farm=grid(s)
    places=[(role,col,pos) for role,col,pos,_,_ in walk(s,f)]
    counts=Counter(r for r,_,_ in places)
    slots=quotas(counts,pasture,farm)
    if not slots:
        raise RuntimeError("未识别到可安排的岗位，停止选入")
    hub(s)
    wood_disp = max(1, counts["伐木"])
    s.report("RUNNING",1," · ".join(
        f"{LABEL[r]} {wood_disp if r=='伐木' else counts[r]}" for r in LABEL
    )+f" · 牧场 {int(pasture)} · 耕作小屋 {int(farm)} · 锻造 1 · 需 {len(slots)} 只")
    return slots,places


def landmark(f,name,x,y):
    g=small(f)
    box=g[y//2-52:y//2+52,x//2-52:x//2+52]
    names=("arrow","altar","pasture") if name!="farm" else ("farm",)
    score,u,v=max((m[1],*m[3]) for k in names
                  for m in [cv2.minMaxLoc(cv2.matchTemplate(box,TILES[k],cv2.TM_CCOEFF_NORMED))])
    if score<.66 and name!="farm":
        # The white arrows rotate. Verify the stationary cream ring and green disk.
        for cy in range(y-18,y+19,2):
            for cx in range(x-14,x+15,2):
                yy,xx=np.ogrid[-44:45,-44:45]
                radius=xx*xx+yy*yy
                crop=f[cy-44:cy+45,cx-44:cx+45]
                ring=crop[(radius>=30**2)&(radius<34**2)]
                disk=crop[radius<26**2]
                b,gc,r=disk.mean(axis=0)
                if (ring.mean(axis=1)>190).mean()>.72 and gc>b+18 and gc>r+4:
                    return cx,cy
    if score<.66:
        raise RuntimeError("未确认派驻图标，已停止")
    return x+2*(u-37), y+2*(v-37)


HATCH_MARKS=[cv2.imdecode(np.frombuffer(base64.b64decode(raw),np.uint8),0)
             for raw in (HATCH_TITLE,DISPATCH_PLUS)]


def vacant_control(f):
    """Look for the white + 派驻 bubble only in the station's left panel."""
    g=small(f)[110:315,30:405]
    best=(0,None)
    for scale in (1.,1.1,.9,1.2):
        mark=cv2.resize(HATCH_MARKS[1],None,fx=scale,fy=scale)
        _,score,_,(x,y)=cv2.minMaxLoc(cv2.matchTemplate(g,mark,cv2.TM_CCOEFF_NORMED))
        if score>best[0]:
            best=score,(60+2*x+mark.shape[1],220+2*y+mark.shape[0])
    return best[1] if best[0]>.79 else None


def change_control(f):
    # Search only the upper-left station panel. Require both the cream border
    # and green disc around a white two-arrow icon.
    g=small(f)[125:295,55:381]
    best=(.69,None)
    for k in ("arrow","pasture","altar"):
        for scale in (1.,.87,1.13):
            tile=cv2.resize(TILES[k],None,fx=scale,fy=scale)
            _,score,_,(u,v)=cv2.minMaxLoc(cv2.matchTemplate(g,tile,cv2.TM_CCOEFF_NORMED))
            if score<=best[0]:
                continue
            x,y=110+2*u+tile.shape[1],250+2*v+tile.shape[0]
            b,green,r=f[y-22:y+22,x-22:x+22].mean(axis=(0,1))
            if green>b+12 and green>r:
                best=score,(x,y)
    return best[1]


def hatch_control(f):
    # Only search the area above the egg basket. The lower controls collect eggs.
    g=cv2.resize(cv2.cvtColor(f[:680,:980],cv2.COLOR_BGR2GRAY),None,
                 fx=.5,fy=.5,interpolation=cv2.INTER_AREA)
    title,plus=HATCH_MARKS
    score,_,pos,_=cv2.minMaxLoc(cv2.matchTemplate(g[:185,:250],title,cv2.TM_SQDIFF_NORMED))
    x,y=pos[0]*2+64,pos[1]*2+24
    patch=g[pos[1]:pos[1]+24,pos[0]:pos[0]+64]
    if score>.12 or cv2.matchTemplate(patch,title,cv2.TM_CCOEFF_NORMED)[0,0]<.65:
        return None,None
    # Anchor to the heading, independent of screenshot cropping.
    cx,cy=x+298,y+177
    region=g[(cy-134)//2:(cy+134)//2,(cx-134)//2:(cx+134)//2]
    for mark,threshold in ((plus,.77),(TILES["arrow"],.75),(TILES["pasture"],.75),(TILES["altar"],.75)):
        h,w=mark.shape
        if region.shape[0]<h or region.shape[1]<w:
            continue
        _,best,_,(u,v)=cv2.minMaxLoc(cv2.matchTemplate(region,mark,cv2.TM_CCOEFF_NORMED))
        if best>=threshold:
            return (x,y),(cx-134+2*u+w,cy-134+2*v+h)
    try:
        return (x,y),landmark(f,"arrow",cx,cy)
    except RuntimeError:
        return (x,y),None


def detail(s,f,label):
    if label=="孵化" and hatch_control(f)[0] is not None:
        return True
    titles=s.reader.texts(f,[(130,225,265,56),(130,240,214,50)])
    if label=="孵化":
        titles+=s.reader.texts(f,[(100,160,380,65),(102,195,320,62),(117,39,151,47)])
    return any(matches_building(label,t) for t in titles)


def picker(s,f,label,role):
    title=s.reader.texts(f,[(1450,215,440,60)])[0]
    if not matches_building(label,title) or "派驻" not in title:
        raise RuntimeError(f"未找到{label}派驻手册")
    if role in FARM:
        y=FARM[role]
        if f[y-10:y+20,2234:2241].mean()<180:
            raise RuntimeError("耕作小屋分页未切换")


def prompt(s,f):
    question,ok=s.reader.texts(f,[(950,690,660,50),(1630,853,112,55)])
    return "其他设备" in question and "精确派驻" in question and ok=="确认"


def read_target(s,f,target):
    job,pet=target["job"],target["pet"]
    expected=pet.scores[job]
    skill,bonus=pet.talents.get(job,("",0))
    button,score=s.reader.texts(f,[(1520,1132,575,59),(1955,708,163,42)])
    record(s,"核对卡片",expected=expected,score=score,button=button)
    if not re.search(r"评分"+str(expected)+r"$",score):
        if re.search(r"评分\d{1,3}$",score):
            return ""
        variants=s.reader.texts(f,[(1952,705,166,49),(1956,711,162,40),(1950,707,171,46)])
        if sum(bool(re.search(r"评分"+str(expected)+r"$",v)) for v in variants)<2:
            return ""
    if skill:
        zs=(821,863,904,944,955,986)
        titles=s.reader.texts(f,[(1596,z,212,43) for z in zs])
        positions=[z for z,t in zip(zs,titles) if skill in t.replace("特猎","狩猎")]
        if not positions:
            zs=tuple(range(795,1016,15))
            titles=s.reader.texts(f,[(1594,z,244,46) for z in zs])
            positions=[z for z,t in zip(zs,titles) if skill in t.replace("特猎","狩猎")]
        if not positions:
            record(s,"技能名未匹配",skill=skill,titles=titles)
            return ""
        if bonus:
            desc=s.reader.texts(f,[(1596,z+42,544,46) for z in positions])
            unit="秒" if skill=="促进孵化" and bonus>50 else "[%％]"
            pattern=r"(?<![\d.])"+re.escape(f"{bonus:g}")+unit
            def matched():
                return any(re.search(pattern,v.replace(" ","")) for v in desc)
            if not matched():
                desc+=s.reader.texts(f,[(1592,z+dy,552,44) for z in positions for dy in (36,48,80)])
            if not matched():
                record(s,"技能效果未匹配",skill=skill,bonus=bonus,desc=desc)
                return ""
    if button not in ("精确派驻","取消精确派驻"):
        options=s.reader.texts(f,[(1600,1130,422,65),(1650,1136,325,56),(1515,1129,590,70)])
        button=next((v for v in ("精确派驻","取消精确派驻") if options.count(v)>=2),"")
    return button


def portrait(f,x,y):
    # The central sprite remains visible when the bottom badge says 当前放置.
    return cv2.cvtColor(f[y-41:y+18,x-32:x+32],cv2.COLOR_BGR2GRAY)


def same_portrait(icon,other):
    # A worker shifts a few pixels when the list reorders or the sprite bobs.
    # Compare aligned inner crops, excluding badges and the highlight border.
    if icon.shape!=other.shape:
        return False
    if min(icon.shape[:2])<24:
        return np.array_equal(icon,other)
    return max(cv2.matchTemplate(a,b[7:-7,7:-7],cv2.TM_CCOEFF_NORMED).max()
               for a,b in ((icon,other),(other,icon)))>.62


def already_used(used,key,icon):
    return any(same_portrait(icon,other) for other in used.get(key,()))


def worker_key(target):
    job,pet=target["job"],target["pet"]
    return job,pet.scores[job],tuple(pet.talents.get(job,("",0)))


MINER_REFS={name:cv2.resize(cv2.imdecode(np.frombuffer(base64.b64decode(raw),np.uint8),0),(64,59))
            for name,raw in MINER_MARKS.items()}


def miner_identity(icon):
    scores=sorted(((float(cv2.matchTemplate(icon,ref[7:-7,7:-7],cv2.TM_CCOEFF_NORMED).max()),name)
                   for name,ref in MINER_REFS.items()),reverse=True)
    return scores[0][1] if scores[0][0]>.55 and scores[0][0]-scores[1][0]>.12 else None


def active_portrait(f):
    cells=[(x,y) for y in (419,615,811) for x in (528,713,899,1083,1267)]
    def highlight(cell):
        x,y=cell
        b,_,r=f[y-42:y+21,x-79:x-61].mean(axis=(0,1))
        return b-r
    best=max(cells,key=highlight)
    return portrait(f,*best) if highlight(best)>=7 else None


def identity_ok(s,target,icon):
    if target["job"]!="采矿" or target["pet"].name not in MINER_REFS:
        return True
    actual=miner_identity(icon) if icon is not None else None
    record(s,"矿工头像",expected=target["pet"].name,actual=actual)
    return actual==target["pet"].name


def verified_worker(s,f,target):
    return (read_target(s,f,target)=="取消精确派驻" and
            identity_ok(s,target,active_portrait(f)))


def choose(s,f,label,target,used):
    role,job,pet=target["role"],target["job"],target["pet"]
    key=worker_key(target)
    picker(s,f,label,role)
    def highlighted(i):
        x,y=(528,713,899,1083,1267)[i%5],419+196*(i//5)
        b,g,r=f[y-42:y+21,x-79:x-61].mean(axis=(0,1))
        return b-r
    for i in sorted(range(15),key=highlighted,reverse=True):
        x,y=(528,713,899,1083,1267)[i%5],419+196*(i//5)
        if np.mean(f[y+61:y+77,x-43:x+43].mean(axis=2)<155)<.28:
            continue
        if highlighted(i)<7:
            s.input(x,y)
            f=s.frame(.52)
            picker(s,f,label,role)
        if highlighted(i)<7:
            s.input(x,y)
            f=s.frame(.52)
            picker(s,f,label,role)
            if highlighted(i)<7:
                continue
        button=read_target(s,f,target)
        icon=portrait(f,x,y)
        if button and not identity_ok(s,target,icon):
            continue
        if button=="取消精确派驻":
            s.input(2255,225)
            return s.frame(.9),key,icon
        if button!="精确派驻":
            continue
        if already_used(used,key,icon):
            record(s,"跳过已有岗位的同分奇波",role=role,card=i)
            continue
        if f[1146:1177,1550:1640,2].mean()<200:
            continue
        record(s,"提交精确派驻",role=role,score=pet.scores[job])
        s.input(1807,1160)
        f=s.frame(.95)
        if prompt(s,f):
            s.input(1655,882)
            f=s.frame(1)
        if not detail(s,f,label):
            f=s.frame(.7)
            if not detail(s,f,label):
                picker(s,f,label,role)
                if verified_worker(s,f,target):
                    s.input(2255,225)
                    return s.frame(.9),key,icon
                s.input(2255,225)
                return s.frame(.9),None,None
        return f,key,icon
    s.input(2255,225)
    return s.frame(.9),None,None


FARM_BAR=cv2.imdecode(np.frombuffer(base64.b64decode(FARM_STATUS),np.uint8),0)
FARM_PETS={"技能位":(1437,565),"浇水":(1092,807),"最高分":(1889,718)}


def farm_worker(f,role):
    # Use the worker's stamina strip as the anchor. The speech bubbles are
    # decorative. Any present worker opens the book, then we select the tab.
    g=cv2.cvtColor(f,cv2.COLOR_BGR2GRAY)
    for x,y in [FARM_PETS[role],*FARM_PETS.values()]:
        roi=g[y+20:y+135,x-140:x+20]
        _,score,_,(u,v)=cv2.minMaxLoc(cv2.matchTemplate(roi,FARM_BAR,cv2.TM_CCOEFF_NORMED))
        if score>.66:
            return x-140+u+86,y+20+v-53
    raise RuntimeError("未检测到耕作小屋奇波体力条")


def record(s,step,**fields):
    if hasattr(s,"trace") and isinstance(s.trace,list):
        s.trace.append(dict(step=step,**fields))


def open_book(s,f,label,role,mark):
    for attempt in range(3):
        if not detail(s,f,label):
            raise RuntimeError("未确认建筑详情 "+label)
        try:
            if role=="孵化":
                _,point=hatch_control(f)
                if not point:
                    point=vacant_control(f)
                if not point:
                    # An occupied hatch station uses a smaller change icon.
                    point=change_control(f)
                if not point:
                    f=s.frame(.4)
                    continue
            elif role in FARM:
                point=farm_worker(f,role)
            else:
                point=vacant_control(f) or change_control(f) or landmark(f,*mark)
        except RuntimeError:
            f=s.frame(.35)
            continue
        record(s,"打开派驻",role=role,point=point)
        s.input(*point)
        for step in range(4):
            f=s.frame(.85 if step==0 else .35)
            try:
                picker(s,f,label,"")
            except RuntimeError:
                continue
            if role in FARM:
                for _ in range(2):
                    if f[FARM[role]-10:FARM[role]+20,2234:2241].mean()>=180:
                        break
                    s.input(2300,FARM[role])
                    f=s.frame(.65)
                    picker(s,f,label,"")
                picker(s,f,label,role)
            return f
    if not detail(s,f,label):
        raise RuntimeError("未能识别"+label+"派驻页面")
    return None


def station(s,target,used):
    role=target["role"]
    label=LABEL.get(role,"牧场" if role=="牧场" else "耕作小屋")
    mark=None if role in FARM else (
        ("pasture",214,398) if role=="牧场" else ("arrow",526,391))
    start=len(s.trace)
    record(s,"进入建筑",role=role,score=target["pet"].scores[target["job"]])
    f=s.frame(1.45)
    done=False
    for _ in range(2):
        book=open_book(s,f,label,role,mark)
        if book is None:
            record(s,"未找到入口",role=role)
            break
        f,key,icon=choose(s,book,label,target,used)
        if key is None:
            continue
        # Returning to the station alone does not prove which worker was placed.
        check=open_book(s,f,label,role,mark)
        if check is None:
            record(s,"未找到复核入口",role=role)
            break
        done=verified_worker(s,check,target)
        if not done:
            # A manual placement can reopen with another card highlighted.
            # Inspect the actual target without submitting or cancelling it.
            for idx in range(15):
                x,y=(528,713,899,1083,1267)[idx%5],419+196*(idx//5)
                if np.mean(check[y+61:y+77,x-43:x+43].mean(axis=2)<155)<.28:
                    continue
                if not same_portrait(portrait(check,x,y),icon):
                    continue
                s.input(x,y)
                check=s.frame(.52)
                picker(s,check,label,role)
                if verified_worker(s,check,target):
                    done=True
                    break
        s.input(2255,225)
        f=s.frame(.9)
        if done:
            used.setdefault(key,[]).append(icon)
            break
    if not detail(s,f,label):
        raise RuntimeError("未返回"+label)
    s.input(2490,60)
    require(s,s.frame(1.5),"建筑管理" if role in LABEL else "家园中枢")
    pet=target["pet"]
    job=target["job"]
    steps=[e["step"] for e in s.trace[start:]]
    reason=next((v for v in ("未找到复核入口","未找到入口","提交精确派驻","技能效果未匹配","技能名未匹配","核对卡片") if v in steps),"未找到可选卡片")
    reason={"提交精确派驻":"已点击但未确认在岗","核对卡片":"评分或按钮未匹配"}.get(reason,reason)
    status="已复核" if done else reason
    record(s,"复核",role=role,verified=done)
    s.audit.append(dict(role=role,name=pet.name,score=pet.scores[job],
                        talent=pet.talents.get(job),verified=done,status=status))
    s.persist()
    s.report("RUNNING",4,f"{label} · {role} · {pet.name} {pet.scores[job]}分 · {status}")
    return done



def place(s,places,ready):
    used={}
    pending=[r for r in ready if r["role"] in LABEL]
    hatch_total=sum(r["role"]=="孵化" for r in pending)
    hatch_index=0
    # Defer success for indistinguishable score/skill pairs until the other
    # buildings in that group have been assigned.
    counts=Counter(worker_key(t) for t in pending)
    revisit=[]
    if pending:
        f,_,_=grid(s)
        for role,col,pos,y,f in walk(s,f,placing=True):
            target=next((r for r in pending if r["role"]==role),None)
            if not target or not any(r==role and c==col and abs(pos-p)<100 for r,c,p in places):
                continue
            if role=="孵化":
                hatch_index+=1
                s.report("RUNNING",4,f"孵化桩 {hatch_index}/{hatch_total} · {target['pet'].name}")
            record(s,"建筑位置",role=role,column=col,position=pos)
            s.input(404+464*col,y)
            done=station(s,target,used)
            pending.remove(target)
            if counts[worker_key(target)]>1:
                revisit.append((col,pos,target))
            elif done:
                yield role
            if not pending:
                break
            after=s.frame()
            if shift(f,after)>10:
                raise RuntimeError("返回后建筑列表位置变化，停止以免重复")
        if pending:
            s.report("RUNNING",4,"未重新找到建筑 "+ "、".join(t["role"] for t in pending))
    if revisit:
        s.report("RUNNING",4,"交叉核对同分同技能岗位，检查是否发生调离")
        f,_,_=grid(s)
        reserved={}
        for role,col,pos,y,f in walk(s,f,placing=True):
            entry=next((e for e in revisit if e[0]==col and abs(e[1]-pos)<100
                        and e[2]["role"]==role),None)
            if entry is None:
                continue
            revisit.remove(entry)
            target=entry[2]
            record(s,"交叉复核",role=role,column=col,position=pos)
            s.input(404+464*col,y)
            if station(s,target,reserved):
                yield role
            if not revisit:
                break
            if shift(f,s.frame())>10:
                raise RuntimeError("同分岗位复核时建筑位置发生变化")
        if revisit:
            s.report("RUNNING",4,f"尚有 {len(revisit)} 个同分岗位未能复核")
    for role in ("牧场",*FARM):
        target=next((r for r in ready if r["role"]==role),None)
        if not target:
            continue
        f=hub(s)
        x=2222 if role=="牧场" else 1715
        label="牧场" if role=="牧场" else "耕作小屋"
        if label not in s.reader.texts(f,[(2140 if x==2222 else 1640,1314,160,50)])[0]:
            raise RuntimeError("未确认入口 "+label)
        s.input(x,1278)
        if station(s,target,used):
            yield role
