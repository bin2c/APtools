# 游戏数据 · 静态资源

「游戏数据」模块第一屏是**属性克制关系图**，图由用户自备，本目录只放图片，不放代码。

## 放图规则

把图片命名为 `attribute-chart` + 扩展名，放在本目录下（即 `public/game-data/`）：

```text
public/game-data/attribute-chart.png     ← 首选
public/game-data/attribute-chart.jpg
public/game-data/attribute-chart.jpeg
public/game-data/attribute-chart.webp
public/game-data/attribute-chart.svg
```

界面按上面顺序探测，命中哪张就用哪张；一张都没有时显示「属性克制图还没有放进来」的占位提示。

- 放好后点模块内右上角「重新检测」，或刷新界面即可，不用重启。
- 打包后图片会被复制到 `dist/game-data/`，随安装包一起分发。
- 建议宽度 ≥ 1600px（界面有「放大查看」全屏预览），背景透明或纯色都可以。

概率数据不在这里：概率表由 `tools/fetch_probability.py` 抓取后落到 `public/probability.json`。
