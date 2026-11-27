# CampusKeep icon / 图标

`CampusKeep.svg` is the original design source: an ivory page in an archive-shaped C, with a teal personal-progress check on a muted dark tile. It contains no university or Canvas marks. / 原创 SVG 以书页、C 形收纳和个人进度勾选组成，不含大学或 Canvas 标志。

Regenerate the checked-in PNG, favicon and ICNS on macOS with Node.js and `sharp`: / macOS 上使用 Node.js 与 `sharp` 重新生成：

```sh
node tools/build_icons.js
```

If `sharp` is supplied by a bundled runtime, set `NODE_PATH` to its `node_modules` directory. / 若使用运行时自带的 `sharp`，将 `NODE_PATH` 指向其 `node_modules`。

`build_native.py` copies `CampusKeep.icns` to `Contents/Resources` before signing and declares `CFBundleIconFile`. The web favicon is copied by the normal source installer. / 原生构建在签名前复制图标并声明 bundle 图标；网页 favicon 随普通源码安装复制。

The 64px tile inset leaves transparent space around the rounded macOS tile. All small and Retina representations come from the same SVG. / 圆角色块周围留透明边距，各尺寸与 Retina 版本均来自同一 SVG。
