# Orbit

Orbit 是一款 Windows x64 桌面工具，用于管理独立的 Chromix 浏览器环境。

## 启动和使用

1. 双击 **C:\Orbit\Start-Orbit.bat**。离线包内含 Python 3.12、运行依赖和 Chromix 内核，启动时无需联网。换机器时复制整个 Orbit 文件夹，或先完整解压离线包。
2. 点击 **添加环境**，可直接使用预填的「环境 01」等名称，也可自行修改。选择「有头」或「无头」后点击「创建」。Orbit 会先在后台无头启动一次，采集并保存指纹，然后自动关闭浏览器。
3. 选中环境并点击 **启动**。首次打开 Google，停止后再次启动会恢复上次的标签页。若只剩空白页或新标签页，则打开 Google。有头模式显示浏览器窗口，无头模式在后台运行。浏览器界面随环境语言切换，默认个人资料名为 Chromium。地址栏默认使用 Google 搜索，也可在浏览器设置中更换。
4. 右键环境可启动、停止、编辑、重置或删除。**重置** 会清空该环境的全部浏览器数据和标签页，保留名称、编号、运行方式和指纹种子。此操作无法撤销。
5. 在 **环境** 中查看最近一次实测值。点击顶部编号、种子、内核版本即可复制。双击数据行或右键选择 **复制值** 可以复制单个值。

### 编排

进入 **编排**，新增流程，添加「打开网页」或「固定等待」。编辑自动保存。右键流程可重命名、复制或删除。右键步骤可插入、添加子步骤或从此处运行。拖动可排序或调整层级。子步骤在父步骤后依次执行，禁用父步骤会跳过整个分组。当前不执行条件判断或循环。

点击 **变量**，每行填写一组 `名称=值`，在参数里用 `{{名称}}` 引用。步骤的「输出」填写变量名，供后续步骤使用。打开网页返回最终网址，固定等待返回设置的毫秒数。运行时的变量变化不写回流程。

选择空闲环境和运行方式，点击 **运行** 或 **单步**。运行方式只对本次生效。流程使用该环境的第一个标签页，结束时关闭本次启动的浏览器。单步执行后若还有可执行步骤，会自动暂停。暂停会冻结等待计时，已发出的网页请求可继续完成。间隔、超时和等待时长均以毫秒计。运行日志可展开、复制或清空。

### 代理

停止环境后，右键选择 **代理**。下拉列表默认选中 SOCKS5，也可选 HTTP 或 HTTPS。可手动填写各项，或在代理信息框中按 Ctrl+V 或右键粘贴。

支持 `地址:端口`、`地址:端口:账号:密码`、`账号:密码:地址:端口`、`地址:端口@账号:密码` 和 `协议://账号:密码@地址:端口`，也可用逗号、竖线或空白分隔四项。未指定协议时采用下拉列表的当前选项。IPv6 地址用方括号包裹。粘贴后，点击 **测试** 或 **保存** 都会先回填再检测。仅保存时会在检测通过后写入配置并关闭窗口。

**测试** 显示连接状态、出口地址、国家地区和请求延迟，5 秒后关闭。**保存** 会重新检测出口，失败时保留原配置。代理窗口内的 **重置** 只清空表单，协议恢复为 SOCKS5。清空后点 **保存** 才会检测直连出口并移除代理。

启动及检测时需要联网。Orbit 使用 Windows 自带的 curl 通过当前连接访问 [ipwho.is](https://ipwhois.io/documentation)，查询出口地区和时区，按国家推断语言。修改代理后先显示新地区配置，启动后刷新实测值。代理不可用时停止启动，不回退到直连。

代理账号和密码在界面及本地数据库中均为明文。请妥善保管数据库和备份。SOCKS5 使用 Chromix 的原生认证，HTTP 和 HTTPS 需要账号时由随附的 Orbit Proxy 扩展处理代理认证。

出口地区来自 IP 查询，语言地区来自浏览器的语言标签。两者一致时只显示出口地区。WebGL 由 SwiftShader 使用 CPU 渲染，GPU 厂商和渲染器显示 Chromix 网页实际读到的值。

界面图标来自 [Lucide](https://lucide.dev/)，许可文件随附于 `orbit/art/lucide`。国旗来自 [flag-icons](https://github.com/lipis/flag-icons)，许可文件随附于 `orbit/art/flags`。地区名称来自 [BrowserLite](https://github.com/Marcus1337X/BrowserLite/tree/main/cli/ui/art)，许可文件随附于 `orbit/art`。

最多添加 10 个环境，同一时间只能运行 1 个。添加环境需要无头启动一次，请先停止当前环境。

环境数据保存在 `%LOCALAPPDATA%\Orbit\workspace`。删除环境会同时删除其浏览器数据。关闭 Orbit 会停止它启动的浏览器。

## 开发验证

在 Windows x64 上从源码构建时，运行以下命令将运行文件放入新目录。构建阶段需要联网获取缺少的依赖。省略 `-OutputDirectory` 可以只准备开发测试所需的运行环境。本地只运行轻量测试。真实内核和完整回归由 GitHub Actions 的「Windows 回归测试」串行执行。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Build-Orbit.ps1 -OutputDirectory C:\Orbit
uv sync --locked
uv run --locked python -m pytest tests/test_window.py -k "store_crud or environment_limits"
```

Orbit 使用 [Chromix v159.0.8154.58](https://github.com/xiaozhou26/Chromix/releases/tag/v159.0.8154.58) 的官方 Windows x64 预编译包，通过 [Patchright](https://github.com/Kaliiiiiiiiii-Vinyzu/patchright-python) 控制本地浏览器。环境列表和指纹详情的布局参考 [BrowserLite](https://github.com/Marcus1337X/BrowserLite)。
