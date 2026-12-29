from conftest import exercise_page, local_origin, LocalPage
from orbit.flows import Flow, FlowRun, Step


class Website(LocalPage):
    def do_GET(self):
        self.send_response(200)
        if self.path == "/file":
            self.send_header("Content-Disposition", "attachment; filename=sample.txt")
            content = b"test download"
        else:
            self.send_header("Content-Type", "text/html")
            content = f"""<title>{self.path}</title>
              <input type=file><a href="/file">Download</a>
              <button onclick="document.title=prompt('Test')">Prompt</button>""".encode()
        self.end_headers()
        self.wfile.write(content)


def test_browser_actions(kernel, tmp_path):
    async def exercise(page):
        flow = Flow("标签页")

        def add(action, output="", **values):
            step = Step.new("browser")
            step.name = action
            step.inputs.update(action=action, **values)
            step.output = output
            flow.steps.append(step)

        await page.goto(origin + "/first")
        await page.goto(origin + "/second")
        add("后退", "前页")
        add("前进", "后页")
        add("刷新")
        add("新建标签页", url=origin + "/third")
        add("切换标签页", by="标题", match="second")
        add("获取网址", "网址")
        add("切换标签页", by="序号", match="2")
        add("获取标题", "标题")
        add("切换标签页", by="网址", match="/second")
        add("关闭标签页")
        screenshot = tmp_path / "page.png"
        target = tmp_path / "received.txt"
        add("页面截图", file=str(screenshot))
        add("上传文件", selector="input", file=str(screenshot))
        add("下载文件", selector="a", file=str(target))
        add("处理弹窗", prompt="已输入")
        click = Step.new("mouse")
        click.inputs.update(selector="button")
        flow.steps.append(click)
        add("获取标题", "弹窗")
        logs = []
        run = FlowRun(flow, logs.append)
        assert await run.execute(page) == "完成", logs[-4:]
        assert run.variables == {"前页": origin + "/first", "后页": origin + "/second",
                                 "网址": origin + "/second", "标题": "/third", "弹窗": "已输入"}
        assert screenshot.read_bytes().startswith(b"\x89PNG")
        assert await run.page.locator("input").evaluate("el => el.files[0].name") == "page.png"
        assert target.read_bytes() == b"test download"
        assert len(run.page.context.pages) == 1

    with local_origin(Website) as origin:
        exercise_page(kernel, tmp_path, exercise)
