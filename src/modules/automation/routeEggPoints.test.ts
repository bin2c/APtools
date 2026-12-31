import { describe, expect, it } from "vitest";
import { ROUTE_EGG_POINTS as pins } from "./routeEggPoints";
import { EGG_CATALOG_NODES } from "@/data/eggCatalog";
import { buildReferenceGuideLines } from "./referenceGuideLines";

describe("egg editor reference set", () => {
  it("maps the original sequence without merging neighbouring nests", () => {
    expect(pins.map(p => p.index)).toEqual(Array.from({length:120}, (_,i) => i+1));
    expect(new Set(pins.map(p => p.id)).size).toBe(120);
    expect(new Set(pins.map(p => [p.region,p.x,p.y].join())).size).toBe(120);
    expect(pins.filter(p => p.label.startsWith("固定奇波蛋 · "))).toHaveLength(17);
    expect(pins.filter(p => p.label.startsWith("普通")).map(p=>p.index)).toEqual([18,39]);
    expect(pins.filter(p => p.label.startsWith("随机"))).toHaveLength(101);
    for (const p of pins) {
      expect(p.x > 0 && p.x < 8192 && p.y > 0 && p.y < 8192).toBe(true);
      expect(pins.some(q => q !== p && q.region===p.region && Math.hypot(q.x-p.x,q.y-p.y)<=p.coverRadius)).toBe(false);
    }
    for (const n of EGG_CATALOG_NODES) {
      expect(pins.find(p=>p.id===n.id)).toMatchObject({region:n.region,x:n.cx,y:n.cy});
    }
  });
  it.each(["xysg","fls"] as const)("keeps all %s pin coordinates in guides", region => {
    const spots=pins.filter(p=>p.region===region).map(p=>({...p,kind:"egg" as const,beaconId:"",beaconName:"",covered:false}));
    expect(spots).toHaveLength(region==="xysg"?67:53);
    const lines=buildReferenceGuideLines(spots,[],region,"egg");
    const coords=lines.flatMap(l=>l.points).map(p=>p.join());
    for(const p of spots) expect(coords).toContain([p.x,p.y].join());
  });
});
