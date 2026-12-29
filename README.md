# Orbit

Orbit 是一款 Windows x64 桌面工具，用于管理独立的 Chromix 浏览器环境。

## 启动和使用

1. 双击 **C:\Orbit\Start-Orbit.bat**。离线包内含 Python 3.12、运行依赖和 Chromix 内核，启动时无需联网。换机器时复制整个 Orbit 文件夹，或先完整解压离线包。
2. 点击 **新建环境**，填写名称，选择运行模式和语言与时区。Orbit 会分配六位编号、独立数据目录和可重复使用的指纹种子。
3. 选中环境并点击 **启动**。有头模式显示浏览器窗口，无头模式在后台运行。右键环境可以启动、停止、编辑或删除。
4. 在 **浏览器实测** 中查看启动时读取的值。在 **环境配置** 中查看保存的参数。双击数据行或右键选择 **复制值**，可以复制单个值。

浏览器实测中的地区来自语言标签，例如 `zh-CN` 的 `CN`。WebGL 由 SwiftShader 使用 CPU 渲染，GPU 厂商和渲染器显示 Chromix 网页实际读到的值。

环境数据保存在 `%LOCALAPPDATA%\Orbit\data`。删除环境会同时删除其浏览器数据。关闭 Orbit 会停止它启动的浏览器。

## 开发验证

在 Windows x64 上从源码构建时，运行以下命令将运行文件放入新目录。构建阶段需要联网获取缺少的依赖。省略 `-OutputDirectory` 可以只准备开发测试所需的运行环境。有 uv 的开发环境接着可串行运行测试，使用真实的有头窗口和无头浏览器。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Build-Orbit.ps1 -OutputDirectory C:\Orbit
uv sync --locked
uv run --locked python -m pytest
```

Orbit 使用 [Chromix v159.0.8154.58](https://github.com/xiaozhou26/Chromix/releases/tag/v159.0.8154.58) 的官方 Windows x64 预编译包，通过 [Patchright](https://github.com/Kaliiiiiiiiii-Vinyzu/patchright-python) 控制本地浏览器。环境列表和指纹详情的布局参考 [BrowserLite](https://github.com/Marcus1337X/BrowserLite)。
