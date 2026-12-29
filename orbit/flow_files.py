import json
from dataclasses import asdict
from uuid import uuid4

from .flows import DEFAULTS, NODES, Flow, Step, walk


def export_flow(store, flow, path):
    library = store.scripts()
    scripts = {}
    for step, _ in walk(flow.steps):
        key = step.inputs.get("script")
        if key:
            if key not in library:
                raise ValueError("引用的脚本不存在")
            scripts[key] = library[key]
    document = {"flow": asdict(flow), "scripts": scripts,
                "defaults": {kind: store.defaults(kind) for kind in DEFAULTS}}
    path.write_text(json.dumps(document, indent=2, ensure_ascii=False), encoding="utf-8")


def unique_name(name, names):
    base = name
    index = 1
    while name in names:
        index += 1
        name = f"{base} ({index})"
    return name


def valid_time(value):
    return type(value) in (int, float) and (value == 0 or 0.1 <= value <= 86400)


def read_flow(path):
    document = json.loads(path.read_text(encoding="utf-8-sig"))
    data = document["flow"]
    flow = Flow(**{**data, "steps": [Step.load(s) for s in data["steps"]]})
    if not isinstance(flow.name, str) or not flow.name.strip() or not valid_time(flow.interval):
        raise ValueError("流程名称或间隔无效")
    if not all(k.isidentifier() and isinstance(v, str) for k, v in flow.variables.items()):
        raise ValueError("流程变量无效")
    defaults = document["defaults"]
    for kind, values in DEFAULTS.items():
        if defaults[kind].keys() != values.keys() or not all(isinstance(v, str) for v in defaults[kind].values()):
            raise ValueError("默认参数无效")
    ids = set()
    for step, _ in walk(flow.steps):
        node = NODES[step.kind]
        if not isinstance(step.id, str) or not step.id or step.id in ids:
            raise ValueError("步骤编号无效")
        ids.add(step.id)
        if (not all(isinstance(v, str) for v in (step.name, step.output, step.note))
                or not all(type(v) is bool for v in (step.enabled, step.breakpoint, step.screenshot, step.otherwise))
                or not valid_time(step.timeout) or not step.timeout
                or (step.interval is not None and not valid_time(step.interval))
                or type(step.retries) is not int or not 0 <= step.retries <= 10
                or step.on_error not in ("continue", "stop")):
            raise ValueError("步骤配置无效")
        settings = step.settings(defaults.get(step.kind))
        if settings.keys() != node.inputs.keys() or not all(isinstance(v, str) for v in settings.values()):
            raise ValueError("步骤参数不完整")
        for k, spec in node.inputs.items():
            if spec.choices and settings[k] not in spec.choices:
                raise ValueError("步骤选项无效")
        if settings.get("script") and settings["script"] not in document["scripts"]:
            raise ValueError("缺少引用的脚本")
    for key, script in document["scripts"].items():
        if not key or not isinstance(script, list) or len(script) != 2 or not all(isinstance(v, str) for v in script):
            raise ValueError("脚本格式无效")
    return flow, document["scripts"], defaults


def import_flow(store, flow, scripts, defaults):
    flow.name = unique_name(flow.name, set(store.list().values()))
    current = {kind: store.defaults(kind) for kind in DEFAULTS}
    library = store.scripts()
    names = {name for name, _ in library.values()}
    mapping = {}
    with store.connect() as db:
        for key, (name, code) in scripts.items():
            if library.get(key) == (name, code):
                mapping[key] = key
                continue
            mapping[key] = uuid4().hex
            name = unique_name(name, names)
            names.add(name)
            db.execute("INSERT INTO scripts VALUES (?,?,?)", (mapping[key], name, code))
        for step, _ in walk(flow.steps):
            for key, value in defaults.get(step.kind, {}).items():
                if value != current[step.kind][key]:
                    step.inputs.setdefault(key, value)
            if step.inputs.get("script"):
                step.inputs["script"] = mapping[step.inputs["script"]]
        return db.execute("INSERT INTO flows(document) VALUES (?)",
                          (json.dumps(asdict(flow), ensure_ascii=False),)).lastrowid
