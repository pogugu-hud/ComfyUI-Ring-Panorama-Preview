# Ring Panorama Preview · 环景 GLB 与五图长条预览

适用于由五片带透明贴图的远景合并生成的 GLB。一个节点提供两个独立开关。

| preview_glb | preview_strip | 运行结果 |
| --- | --- | --- |
| 开 | 开 | 模型缩略图、可旋转的模型页面、五图长条 |
| 开 | 关 | 模型缩略图和可旋转的模型页面 |
| 关 | 开 | 五图长条 |
| 关 | 关 | 跳过预览渲染，只输出 GLB 下载地址 |

## 批量结果接线

| 输出口 | 类型 | 接到哪里 |
| --- | --- | --- |
| `viewer_url` | STRING | 交互查看页，保留原来的第一个输出口 |
| `glb_download_url` | STRING | 单独接 `Show Text 🐍`，每条任务输出对应 GLB 的下载地址 |
| `model_image` | IMAGE | 接一个 `Save Image`，建议文件名前缀为 `ring/model` |
| `strip_image` | IMAGE | 接另一个 `Save Image`，建议文件名前缀为 `ring/strip` |

批量结果页收集两个 Save Image 节点的图片。关闭某项预览会跳过对应的保存分支。GLB 下载地址始终指向上游生成的模型，文件的保留时间取决于工作台的输出存储。批跑时请连接上游下载地址，或在 `viewer_origin` 填写可从结果页访问的工作台源地址。复制房间后优先填写新房间的源地址，插件会根据当次模型路径生成链接。

## 安装与连接

1. 在 BA Manager 的「通过 URL 链接下载 → 插件下载」中填写本仓库的 Git URL，选择分支 `main`，下载并按工作台提示重启。在本地 ComfyUI 可将仓库克隆到 `custom_nodes` 后重启。
2. 搜索 `Ring Panorama Preview`。将上游合并节点的 `glb_path` 接到同名输入，将 `download_url` 接到同名输入。
3. 打开需要的开关并运行。模型缩略图使用 GLB 的顶点、三角形和 UV。长条图按模型内五片的顺序、等高等比横向拼接，保留透明边缘在灰蓝底色上的混合效果。
4. 打开 `viewer_url` 后可拖动旋转、滚轮缩放、点击复位。复制工作流后，如果链接指向旧工作台，在 `viewer_origin` 填写当前工作台的 HTTPS 源地址。该字段会覆盖上游链接的源地址。预览文件保存在 ComfyUI 临时目录，清理后重新运行即可。

## 模型支持范围

模型须位于当前 ComfyUI 的输出目录。支持 GLB 2.0 中带内嵌基础色 PNG/JPEG、UV 和三角形网格的静态远景，读取场景节点变换。五图模式适用于每片对应一个图元的五片模型。模型预览按基础色与透明度显示，未实现动画、完整 PBR 光照、压缩网格或外部贴图。交互页面使用浏览器 WebGL，贴图内嵌，运行时无需第三方服务。

依赖使用 ComfyUI 环境中的 NumPy、Pillow 和 aiohttp。

## 五片 GLB 单独下载与 ZIP 打包

搜索 `Ring Panel Downloads`。按片号把五个单片导出节点的 `glb_path` 接到 `glb_path_1` 至 `glb_path_5`。在 BA 的 `workbench_url` 中填写当前工作台的 HTTPS 源地址。留空时生成适用于同源 ComfyUI 的相对链接。

运行后，`panel_01_url` 至 `panel_05_url` 提供单片下载，`zip_url` 提供包含五个 GLB 的压缩包。批跑时将 `all_links` 接到一个独立的 `Show Text 🐍`，每条结果就有一份带文件名的六项下载清单。

五个单片链接直接指向上游本次导出的原始 GLB。ZIP 使用工作台原生文件下载接口，归档完成后保存到输出目录下的 `ring-panel-downloads/ring-panels-<本次编号>.zip`。包内文件按输入顺序添加 01 至 05 前缀。单片链接随上游原文件保留，ZIP 独立保留打包时的五片内容。
