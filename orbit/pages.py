from pathlib import Path

from .mouse import initial_pointer, visual_target
from .visual import visual_points

OPERATIONS = ("新建标签页", "切换标签页", "关闭标签页", "刷新", "前进", "后退", "获取标题",
              "获取网址", "页面截图", "上传文件", "下载文件", "处理弹窗")


def page_fields(values):
    action = values["action"]
    keys = {"action"}
    if action == "新建标签页":
        keys.add("url")
    if action == "切换标签页":
        keys.update({"by", "match"})
    if action in ("上传文件", "下载文件"):
        keys.update({"selector", "file"})
    if action == "页面截图":
        keys.add("file")
    if action == "处理弹窗":
        keys.add("reply")
        if values["reply"] == "确定":
            keys.add("prompt")
    return keys


async def switch(context, by, match):
    pages = context.pages
    if by == "序号":
        if not match.isdecimal() or not 1 <= int(match) <= len(pages):
            raise ValueError("标签页序号超出范围")
        return pages[int(match) - 1]
    matches = []
    for page in pages:
        text = await page.title() if by == "标题" else page.url
        if match in text:
            matches.append(page)
    if len(matches) != 1:
        raise ValueError("未找到唯一匹配的标签页")
    return matches[0]


def save_path(value):
    path = Path(value)
    if not path.is_absolute():
        raise ValueError("请填写完整的保存路径")
    if path.exists():
        raise ValueError("文件已存在，请更换文件名")
    path.parent.mkdir(exist_ok=True, parents=True)
    return path


async def click_text(run, text):
    page = run.page
    point, = await visual_points(page, [text])
    async with visual_target(page, text, point) as target:
        await target(point)
        await page.mouse.click(*point)
        run.pointer = point


async def browser_action(run, action, **values):
    page = run.page
    context = page.context
    if action == "切换标签页":
        page = await switch(context, values["by"], values["match"])
    elif action == "新建标签页":
        page = await context.new_page()
        run.page = page
        await initial_pointer(run)
        if values["url"]:
            await page.goto(values["url"], wait_until="domcontentloaded", timeout=0)
    elif action == "关闭标签页":
        if len(context.pages) == 1:
            raise ValueError("请保留一个标签页")
        index = context.pages.index(page)
        await page.close()
        page = context.pages[min(index, len(context.pages) - 1)]
    elif action in ("刷新", "前进", "后退"):
        navigate = {"刷新": page.reload, "前进": page.go_forward, "后退": page.go_back}[action]
        # 从前进后退缓存恢复的文档不会再次发送 DOMContentLoaded。
        await navigate(wait_until="commit" if action != "刷新" else "domcontentloaded", timeout=0)
        return page.url
    elif action == "获取标题":
        return await page.title()
    elif action == "获取网址":
        return page.url
    elif action == "页面截图":
        path = save_path(values["file"])
        await page.screenshot(path=path, full_page=True, timeout=0)
        return str(path)
    elif action == "上传文件":
        path = Path(values["file"])
        if not path.is_absolute() or not path.is_file():
            raise ValueError("请指定已存在的文件")
        if "visual" in values:
            async with page.expect_file_chooser(timeout=0) as pending:
                await click_text(run, values["visual"])
            chooser = await pending.value
            await chooser.set_files(path, timeout=0)
        else:
            await page.locator(values["selector"]).set_input_files(path, timeout=0)
        return str(path)
    elif action == "下载文件":
        path = save_path(values["file"])
        async with page.expect_download(timeout=0) as pending:
            if "visual" in values:
                await click_text(run, values["visual"])
            else:
                await page.locator(values["selector"]).click(timeout=run.flow.timeout_for(run.current) * 1000)
        download = await pending.value
        await download.save_as(path)
        return str(path)
    elif action == "处理弹窗":
        if page in run.dialogs:
            page.remove_listener("dialog", run.dialogs.pop(page))

        async def handle(dialog):
            run.dialogs.pop(page, None)
            if values["reply"] == "取消":
                await dialog.dismiss()
            else:
                await dialog.accept(values["prompt"] if dialog.type == "prompt" else None)
            run.debug("弹窗已处理 · " + dialog.message)

        run.dialogs[page] = handle
        page.once("dialog", handle)
        return "下一次弹窗 · " + values["reply"]
    await page.bring_to_front()
    run.page = page
    if action != "新建标签页":
        run.pointer = (0, 0)
    return page.url
