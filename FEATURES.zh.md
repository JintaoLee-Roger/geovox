# geovox 功能总览

[English](FEATURES.md) | 中文

geovox 能做什么，每个功能一行。为什么用它见 [README](README.md)，具体用法见各章末尾的文档页（英文），"想做什么 → 用哪个接口"见 [GUIDE](geovox/GUIDE.md)。要和别的工具比较，先看[问答](docs/faq.md)（英文）：为什么计算交给专门的库更好，哪些数值是精确的。

## 1. 数据与坐标

- **不写代码打开文件**：运行 `geovox`，在页面上点 Open 或 Overlay；也可以用命令行。支持 `.npy`、原始二进制、SEG-Y、Zarr 和 seisvol 容器。
- **能像 NumPy 一样索引就行**：对象有 `shape`、`dtype`，能切片即可；NumPy、内存映射、Zarr、HDF5，或[自己写的类](docs/scenes.md#your-data-anything-indexed-like-a-numpy-array)，按 `data[x, y, z]`（inline、crossline、时间或深度）索引。
- **任意轴顺序**：按 `t, x, i` 等顺序存储的文件直接读取，不用重写（`--order`，或在页面上点选）。
- **坐标**：每个轴可设名称、单位、起点和步长（`Viewer(coordinates=...)`），位置可在采样索引和数据坐标之间换算。
- **地图坐标**：上百万的东、北坐标直接使用，不损失精度。
- **不只是规则网格**：任意形状的三角网格、曲面、井和点都能显示，有没有体数据都可以。

详见 [Opening files without code](docs/open-files.md)

## 2. 体数据与切片

- **每个方向多张切片**，各自移动和隐藏（`pos`、`add_slice`）。
- **移动切片**用鼠标或键盘，拖动时也可以显示全分辨率（`full_res_drag`）。
- **RGB(A) 体**按自身颜色显示，如分频、PCA 特征（4D 数组）。
- **体渲染**：用全部样点显示河道、断层或地质体（要能放进显存），不透明度可调（`Viewer(volume_rendering=True)`）；可画成半透明云、沿视线的最大值，或在某个值处画出带光照的曲面，拖动即可改变这个值（`mode`）。
- **交线**：切片相交处画线。

详见 [Building scenes](docs/scenes.md)

## 3. 叠加与色表

- **叠加**断层、标签、属性或预测结果（`add_mask`）：最多 5 个体图层，含底图。
- **多个标签合成一层**，看到哪张切片就合并哪张（`tools.merge_labels`）。
- **每层单独设置** `cmap`、`clim`、`alpha`、`visible`、`interp`；标签边界保持清晰。
- **网格不同也能叠加**：只覆盖局部或采样更稀的图层（`origin`、`step`），以及表示“没有数据”的值（`nodata`）。
- **透明**：隐藏最小值、最大值或指定类别（`colormaps.with_alpha`）。
- **离散类别**各用一种颜色（`colormaps.discrete`），色标上可标出类别名（`classes={1: "河道"}`）。
- **等值线**：在切片上画出任一图层的等值线，可以只要线不要颜色，间隔实时可调（`contours`）。
- **对数着色**：适合跨越几个数量级的数值，如电阻率（`norm="log"`），色标按对数标刻度。
- **三个属性的 RGB 融合**，各自的范围可实时调整（`blend="add"`）。
- **各方向切片用不同色表**：`cmap={"x": ..., "y": ..., "z": ...}`。
- **色表**：自带 55 个地震和属性色表（`colormaps.names()`），也可用任意 matplotlib 色表或颜色列表。

详见 [Colormaps](docs/scenes.md#colormaps)

## 4. 曲面、井与点

- **层位、地质体、任意剖面**可由体数据和解释结果生成（`tools.horizon`、`isosurface`、`section`）。
- **曲面上叠加数值层**，最多 8 层，样式各自独立（`add_mesh_layer`），如在层位振幅上叠加河道标签。
- **纹理**：把数值网格或图片贴到网格上（`uv`、`texture`）；可显示三角形边线或线框；平滑着色或平面着色。
- **井轨迹、射线、光纤**（`add_lines`）和**点云**（`add_points`）按数值着色，可带属性和文字标签；点的大小可随某个属性变化，如震级（`size_by`）。
- **换属性、按范围过滤、换色表**：可按任一属性着色（`color_by`），只显示数值在某个范围内的部分（`filter`），线性或对数着色；都由显卡完成，几百万个点也不用重新传输。
- **曲面上的等值线**：按深度、位置或任一数值来画，与曲面用什么着色无关（`contours`）。
- **测井曲线画成管子**，半径和颜色随数值变化（`tools.tube`）。
- **粗细**按屏幕像素，或按采样单位，放大时井随之变粗（`units="samples"`）。
- **数值按顶点、三角面或线段给**（`values`、`face_values`、`segment_values`）：网格单元、岩性分区、井段的突变原样保留。
- **会动、会变的几何**：原地替换位置、数值，或者三角面本身，用于模拟和换等值面（`update_arrays`）。

详见 [Surfaces from volumes and interpretations](docs/scenes.md#surfaces-from-volumes-and-interpretations)

## 5. 视图与交互

- **相机**：旋转、平移、缩放、视场角，各轴比例可调。
- **坐标轴**：刻度、名称、切片位置标签、外框、网格、方向小部件、指北箭头，各部分可单独开关（`Viewer(axes=True)`）。坐标轴、标签和色标共用一个字号（`axes=dict(font_size=18)`）。
- **裁剪**：用长方体或平面切开场景（`update_scene(clip=...)`），个别对象可以不裁（`clip: false`）。
- **点选**：点击得到位置、数值和属性，如测深。左下角的读数可以隐藏（`show_pick=False`）。
- **半透明正确**：多层曲面叠在一起，从哪一侧看都对。
- **光照**按网格设置，光可以跟着相机，也可以指定方向（`light_direction`）；点云可用 EDL 显出形状（`edl=True`）。
- **设置面板**：以上都能在页面里调；可为选定图层显示色标。

详见 [Mouse and keyboard](docs/open-files.md#mouse-and-keyboard)

## 6. 多数据集对比

- **并排显示**（`compare_with`、`--compare`）。
- **闪烁对比**（blink comparison）：放大其中一个，用 `[` 和 `]` 在同一位置来回换数据，视角和切片都不变，
  只有不同的地方会闪（`mode="single"`、`--compare-mode single`）。
- **卷帘对比**：两个数据集叠在同一位置，拖动分界线比较（`mode="swipe"`、`--compare-mode swipe`）。
- **联动**相机和切片，随时可以解除。
- **样式**各视图独立。

详见 [Comparing datasets](docs/scenes.md#comparing-datasets)

## 7. 远程与大数据

- **数据留在服务器上**，只用一个端口，普通 SSH 隧道就能访问。
- **网慢也不用等**：切片马上跟着鼠标走，先是粗略画面，停下后变清晰；转动和换颜色不经过网络。
- **文件再慢也不会卡住**：读数据时照样能拖动、调色、裁剪。
- **切片边读边变清楚**，读得快的切片不用排在慢的后面。
- **能中断，也能接着读**：移走就停，移回来从停下的地方继续；读过的部分会重复使用。
- **看过的切片马上回来**：页面会留着收到的切片（最多 256 MB），再拖回去不用重新传。
- **只读取要显示的部分**：先是小预览，再按屏幕需要的分辨率读切片；隐藏图层的切片不读。读到一半增删图层、改裁剪范围，只补读缺的部分。
- **大文件马上打开**，不用等预览读完。文件里存有低分辨率层级的，先显示低分辨率。
- **可以不要预览**：`Viewer(preview=False)` 只读你看的切片，数据没到时显示全 0。
- **只打开一部分**：裁剪框同时限制读取范围（`Viewer(clip=...)`），这部分的预览也更细。
- **传的是数值，不是图片**：换色表、调范围都不用重新读切片。
- **精度可选**：默认 8 位，显示范围变窄时自动加精；标签保持精确；另有 `encoding="u16"`、`"f2"`、`"f4"`。
- **刷新页面**不会重复传输没变的数据。

详见 [How it works](docs/how-it-works.md)

## 8. AI 与脚本控制

- **每个使用者都有自己的视角**，人和 AI 都是：AI 在自己的页面里翻看数据，把发现标到你的页面上，你的视角不动。
- **同一组命令**：Python（`SceneClient`）和 MCP 工具（`geovox-mcp`）都能用，在服务器上或经隧道运行都行。
- **查询**：`describe`、`capabilities`、精确值（`sample`）、统计和标签计数（`stats`），不需要打开浏览器。
- **修改**：`update_scene` 先校验再执行，出错时给出允许的字段和范围。
- **写回结果**：点、线、曲面、切片、体图层；源文件只读。
- **检查**：`wait_ready` 后用 `capture` 截取用户的页面，或用 `render_scene` 另外出图，不影响用户。
- **看到用户所见**：`get_state`、`list_views`、`pick`。
- **给 AI 的指南**随包安装：`geovox guide`。

详见 [Control from scripts and agents](docs/control.md)

## 9. 实时更新与自定义工具

- **Python 回调**：点击（`on_pick`）、视图变化（`on_change`）、自己网页发来的消息（`on_message`）。
- **交互式推理**：点一下，运行模型，结果直接显示在切片上（`update_slice`）。
- **换数据不用刷新页面**：`refresh_layer`、`add_layer`；多处改动可用 `batch` 一起显示。
- **共享同一场景**：所有打开的页面同步更新，后打开的页面也是同样的状态。
- **自己的 three.js 对象**：geovox 没有的东西用自己的脚本画，NumPy 数组、文件和参数直接从 Python 传过去；可以动，可以原地更新，图片和导出的文件里也有（`add_custom`）。
- **自己的网页**由同一进程提供，按钮和布局自定（`Viewer(host_dir=...)`）。
- **嵌入**任意网页，支持事件和视图联动（`embedViewer`、`linkViews`）。
- **Jupyter**：在单元格里显示实时查看器（`geovox.display`）。

详见 [Live updates and callbacks](docs/live.md)、[Your own page, Jupyter and embedding](docs/web.md)

## 10. 保存与分享

- **矢量图**：存成 PDF，坐标轴、标签、网格和色标都是线条和文字，放多大都清楚，还能再编辑，字体已嵌入；三维画面是其中的一张图（`save_pdf`，或页面上的 PDF）。
- **高分辨率**：按你选的大小重画三维画面，最大 8000 像素，不受窗口大小限制，切片也按需要的精细程度重新读取（`pixels=`）。
- **图片**：PNG 或 JPEG，背景透明、裁掉空白、可带色标（`save_png`、`render_scene`、快捷键 `s`）；色标可以单独存成 PDF。
- **单个 HTML 文件**：不需要 Python 和服务器就能打开，切片位置由你选（`export_html`，或页面上的 Save HTML）。
- **网站上放很多场景**：各页共用相同的切片、网格和代码，用到哪张切片再下载哪张（`export_html(..., data=文件夹)`）。
- **保存视图**：相机、切片、颜色、裁剪、点和线存成一个小 JSON 文件（`save_scene`、`load_scene`）。
- **隐藏设置**：给别人展示时只能旋转、缩放和移动切片（`Viewer(controls=False)`、`--no-controls`、`?controls=0`）。

详见 [Saving and sharing](docs/share.md)

## 示例入口

在 `geovox` 目录下运行。各脚本开头写有参数说明。

| 场景 | 命令 |
| --- | --- |
| 基础切片 | `python examples/demo_npy.py IMPEDANCE.npy FAULT.npy` |
| 层位、地质体和测井 | `python examples/demo_scene.py` |
| 从 Zarr 断层标签生成点云 | `python examples/demo_fault_cloud.py store.zarr` |
| 点选回调、局部 mask 和网格更新 | `python examples/demo_live.py` |
| 大地坐标下的井、微地震事件和层位（无数据体） | `python examples/demo_map.py` |
| Jupyter notebook | `examples/demo_notebook.ipynb` |
