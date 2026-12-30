"""为拾取到的元素生成稳定且唯一的网页定位规则。"""

RULE = r"""function() {
    const target = this.nodeType === 1 ? this : this.parentElement;
    if (!target || target.ownerDocument !== document || target.getRootNode() !== document)
        throw Error("请在主文档中拾取元素");

    const candidates = [];
    const add = (rule, score, exactText) => {
        if (rule && rule.length < 700 && !candidates.some(item => item.rule === rule))
            candidates.push({rule, score, exactText});
    };
    const safe = value => value && value.length <= 160 && !/[\u0000-\u001f\u007f]/.test(value);
    const unstable = value => /(^|[-_:])(?:[0-9]{5,}|[a-f\d]{8,})(?=$|[-_:])/i.test(value) ||
        /^(?:react|ember|radix|headlessui|mui|chakra|ant-design|auto|generated)[-_:]/i.test(value) ||
        /^:r[0-9a-z]+:$/i.test(value);
    const tagOf = node => CSS.escape(node.localName);
    const attributes = node => {
        const tag = tagOf(node);
        const parts = [];
        for (const [key, base] of [
            ["data-testid", 1], ["data-test", 3], ["data-qa", 4], ["aria-label", 8],
            ["placeholder", 10], ["name", 12], ["alt", 14], ["title", 17], ["id", 18],
            ["href", 24], ["type", 27]
        ]) {
            const value = node.getAttribute(key);
            if (!safe(value)) continue;
            const score = base + (unstable(value) ? 65 : 0);
            const part = key === "id" ? "#" + CSS.escape(value) : "[" + key + "=" + JSON.stringify(value) + "]";
            parts.push({part, score});
        }

        const rules = [];
        for (const item of parts) {
            rules.push({rule: tag + item.part, score: item.score});
            rules.push({rule: item.part, score: item.score + (item.part[0] === "#" ? -1 : 2)});
        }
        const preferred = parts.slice(0, 8);
        for (let i = 0; i < preferred.length; i++) {
            for (let j = i + 1; j < preferred.length; j++) {
                rules.push({rule: tag + preferred[i].part + preferred[j].part,
                            score: Math.max(preferred[i].score, preferred[j].score) + 5});
            }
        }
        for (const name of [...node.classList].slice(0, 4)) {
            if (!safe(name) || unstable(name) || name.length > 80) continue;
            const classRule = tag + "." + CSS.escape(name);
            rules.push({rule: classRule, score: 48});
            for (const item of preferred.slice(0, 4))
                rules.push({rule: tag + item.part + "." + CSS.escape(name), score: item.score + 4});
        }
        return rules;
    };
    const matches = item => {
        try {
            if (item.exactText !== undefined) {
                const tag = item.rule.slice(0, item.rule.lastIndexOf(":text-is("));
                const found = Array.from(document.querySelectorAll(tag)).filter(node =>
                    (node.textContent || "").trim().replace(/\s+/g, " ") === item.exactText);
                return found.length === 1 && found[0] === target;
            }
            const found = document.querySelectorAll(item.rule);
            return found.length === 1 && found[0] === target;
        } catch (_) {
            return false;
        }
    };

    const own = attributes(target);
    for (const item of own) add(item.rule, item.score);
    const ownParts = [];
    for (const item of own) {
        const tag = tagOf(target);
        if (item.rule.startsWith(tag)) {
            const part = item.rule.slice(tag.length);
            if (part && !ownParts.some(existing => existing.part === part))
                ownParts.push({part, score: item.score});
        }
    }
    const text = (target.textContent || "").trim().replace(/\s+/g, " ");
    const exactText = text && text.length <= 100 && !target.children.length && !/[\u0000-\u001f]/.test(text)
        ? text : undefined;
    const textRule = exactText === undefined ? "" : tagOf(target) + ":text-is(" + JSON.stringify(exactText) + ")";
    if (textRule) add(textRule, 35, exactText);

    // 先测试元素本身的稳定属性，再测试少量唯一祖先和目标组合。
    let ancestor = target.parentElement;
    for (let depth = 1; ancestor && ancestor !== document.body && depth <= 5; depth++, ancestor = ancestor.parentElement) {
        const scopes = attributes(ancestor).sort((a, b) => a.score - b.score || a.rule.length - b.rule.length);
        const uniqueScopes = [];
        for (const scope of scopes) {
            try {
                if (document.querySelectorAll(scope.rule).length === 1) uniqueScopes.push(scope);
            } catch (_) {}
            if (uniqueScopes.length === 4) break;
        }
        const tag = tagOf(target);
        for (const scope of uniqueScopes) {
            add(scope.rule + " " + tag, scope.score + 12 + depth);
            add(scope.rule + " > " + tag, scope.score + 9 + depth);
            for (const item of ownParts.slice(0, 6)) {
                add(scope.rule + " " + tag + item.part, scope.score + item.score + 10 + depth);
                add(scope.rule + " > " + tag + item.part, scope.score + item.score + 8 + depth);
            }
            if (textRule) {
                add(scope.rule + " " + textRule, scope.score + 35 + depth, exactText);
                add(scope.rule + " > " + textRule, scope.score + 33 + depth, exactText);
            }
        }
    }

    // 结构路径只在前面的候选都无法唯一定位时才尝试，最多六层。
    const path = [];
    let node = target;
    while (node && node.nodeType === 1 && node !== document.documentElement && path.length < 6) {
        let part = tagOf(node);
        const peers = node.parentElement && Array.from(node.parentElement.children)
            .filter(child => child.localName === node.localName);
        if (peers && peers.length > 1) part += ":nth-of-type(" + (peers.indexOf(node) + 1) + ")";
        path.unshift(part);
        node = node.parentElement;
        if (node && node !== document.body && node !== document.documentElement) continue;
        if (node) path.unshift(tagOf(node));
        break;
    }
    if (path.length) add(path.join(" > "), 10000);

    candidates.sort((a, b) => a.score - b.score || a.rule.length - b.rule.length || a.rule.localeCompare(b.rule));
    for (const candidate of candidates) if (matches(candidate)) return candidate.rule;
    throw Error("无法生成唯一规则，请手动填写");
}"""
