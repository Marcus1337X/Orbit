# Orbit

Orbit 是一款 Windows x64 桌面工具，用于管理独立的 Chromix 浏览器环境。

## 启动和使用

1. 双击 **C:\Orbit\Start-Orbit.bat**。离线包内含 Python 3.12、运行依赖和 Chromix 内核，启动时无需联网。换机器时复制整个 Orbit 文件夹，或先完整解压离线包。
2. 点击 **添加环境**，可直接使用预填的「环境 01」等名称，也可自行修改。选择「有头」或「无头」后点击「创建」。Orbit 会先在后台无头启动一次，采集并保存指纹，然后自动关闭浏览器。
3. 选中环境并点击 **启动**。首次打开 Google，停止后再次启动会恢复上次的标签页。若只剩空白页或新标签页，则打开 Google。有头模式显示浏览器窗口，无头模式在后台运行。浏览器界面随环境语言切换，默认个人资料名为 Chromium。地址栏默认使用 Google 搜索，也可在浏览器设置中更换。
4. 右键环境可启动、停止、编辑、重置或删除。**重置** 会清空该环境的全部浏览器数据和标签页，保留名称、编号、运行方式和指纹种子。此操作无法撤销。
5. 在 **环境** 中查看最近一次实测值。点击顶部编号、种子、内核版本即可复制。双击数据行或右键选择 **复制值** 可以复制单个值。旧环境首次启动后会保存实测值。

生成指纹和每次启动环境时需要联网。Orbit 通过 [ipwho.is](https://ipwhois.io/documentation) 查询本机出口 IP 的国家或地区和时区，根据地区推断常用语言。查询失败时，恢复网络后点击启动即可重试。

出口地区来自 IP 查询，语言地区来自浏览器的语言标签。两者一致时只显示出口地区。WebGL 由 SwiftShader 使用 CPU 渲染，GPU 厂商和渲染器显示 Chromix 网页实际读到的值。

界面图标来自 [Lucide](https://lucide.dev/)，许可文件随附于 `orbit/art/lucide`。国旗来自 [flag-icons](https://github.com/lipis/flag-icons)，许可文件随附于 `orbit/art/flags`。地区名称来自 [BrowserLite](https://github.com/Marcus1337X/BrowserLite/tree/main/cli/ui/art)，许可文件随附于 `orbit/art`。

最多添加 10 个环境，同一时间只能运行 1 个。添加环境需要无头启动一次，请先停止当前环境。

环境数据保存在 `%LOCALAPPDATA%\Orbit\data`。删除环境会同时删除其浏览器数据。关闭 Orbit 会停止它启动的浏览器。

## 开发验证

在 Windows x64 上从源码构建时，运行以下命令将运行文件放入新目录。构建阶段需要联网获取缺少的依赖。省略 `-OutputDirectory` 可以只准备开发测试所需的运行环境。本地只运行轻量测试。真实内核和完整回归由 GitHub Actions 的「Windows 回归测试」串行执行。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Build-Orbit.ps1 -OutputDirectory C:\Orbit
uv sync --locked
uv run --locked python -m pytest tests/test_window.py -k "existing_environment or store_crud"
```

Orbit 使用 [Chromix v159.0.8154.58](https://github.com/xiaozhou26/Chromix/releases/tag/v159.0.8154.58) 的官方 Windows x64 预编译包，通过 [Patchright](https://github.com/Kaliiiiiiiiii-Vinyzu/patchright-python) 控制本地浏览器。环境列表和指纹详情的布局参考 [BrowserLite](https://github.com/Marcus1337X/BrowserLite)。
