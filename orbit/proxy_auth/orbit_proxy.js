// 仅代理认证使用凭据。会话存储随浏览器退出清空。
const attempted = new Set();
const urls = {urls: ["<all_urls>"]};
const clear = ({requestId}) => attempted.delete(requestId);
chrome.webRequest.onCompleted.addListener(clear, urls);
chrome.webRequest.onErrorOccurred.addListener(clear, urls);

async function authorize({challenger, requestId}) {
    if (attempted.has(requestId)) return {cancel: true};
    const {proxy} = await chrome.storage.session.get("proxy");
    if (!proxy || challenger.host !== proxy.host || challenger.port !== proxy.port)
        return {cancel: true};
    attempted.add(requestId);
    return {authCredentials: {username: proxy.username, password: proxy.password}};
}

chrome.webRequest.onAuthRequired.addListener((details, respond) => {
    if (!details.isProxy) return respond({});
    authorize(details).then(respond, () => respond({cancel: true}));
}, urls, ["asyncBlocking"]);
