import { afterEach, describe, expect, it, vi } from "vitest";
import { starSnapshotBridge as bridge } from "./starSnapshotBridge";

describe("星彩日历证据预览", () => {
  const original = "E:/星彩/2026-12-27/xysg_evidence.png";
  const thumbnail = "E:/星彩/2026-12-27/xysg_evidence.thumb.png";

  afterEach(() => { vi.restoreAllMocks(); });

  it("列表只读缩略图，点开时原图路径仍可用", async () => {
    const read = vi.spyOn(bridge, "readStarSnapshotDataUrl")
      .mockResolvedValueOnce("preview").mockResolvedValueOnce("full");
    expect(await bridge.readStarPreview(original)).toBe("preview");
    expect(read).toHaveBeenCalledTimes(1);
    expect(read).toHaveBeenNthCalledWith(1, thumbnail);
    expect(await bridge.readStarSnapshotDataUrl(original)).toBe("full");
    expect(read).toHaveBeenNthCalledWith(2, original);
  });

  it("旧版没有缩略图时仍能打开原有截图", async () => {
    const read = vi.spyOn(bridge, "readStarSnapshotDataUrl")
      .mockRejectedValueOnce(new Error("missing preview")).mockResolvedValueOnce("old");
    expect(await bridge.readStarPreview(original)).toBe("old");
    expect(read).toHaveBeenLastCalledWith(original);
  });

  it("路线总览直接使用原图", async () => {
    const read = vi.spyOn(bridge, "readStarSnapshotDataUrl").mockResolvedValueOnce("map");
    expect(await bridge.readStarPreview("route.png")).toBe("map");
    expect(read).toHaveBeenCalledTimes(1);
    expect(read).toHaveBeenCalledWith("route.png");
  });
});
