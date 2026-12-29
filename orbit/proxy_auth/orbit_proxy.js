// 仅代理认证使用凭据。会话存储随浏览器退出清空。
const attempted = new Set();
const urls = {urls: ["<all_urls>"]};
const clear = ({requestId}) => attempted.delete(requestId);
chrome.webRequest.onCompleted.addListener(clear, urls);
chrome.webRequest.onErrorOccurred.addListener(clear, urls);

// 恢复标签页可能早于控制端写入本次会话凭据。
function credentials() {
    return new Promise((resolve, reject) => {
        const finish = proxy => {
            clearTimeout(timer);
            chrome.storage.session.onChanged.removeListener(changed);
            resolve(proxy);
        };
        const changed = changes => finish(changes.proxy?.newValue);
        const timer = setTimeout(finish, 8000);
        chrome.storage.session.onChanged.addListener(changed);
        chrome.storage.session.get("proxy").then(({proxy}) => {
            if (proxy) finish(proxy);
        }, reject);
    });
}

async function authorize({challenger, requestId}) {
    if (attempted.has(requestId)) return {cancel: true};
    const proxy = await credentials();
    if (!proxy || challenger.host.replace(/^\[|\]$/g, "") !== proxy.host || challenger.port !== proxy.port)
        return {cancel: true};
    attempted.add(requestId);
    return {authCredentials: {username: proxy.username, password: proxy.password}};
}

chrome.webRequest.onAuthRequired.addListener((details, respond) => {
    if (!details.isProxy) return respond({});
    authorize(details).then(respond, () => respond({cancel: true}));
}, urls, ["asyncBlocking"]);
