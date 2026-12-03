const html = (content, status = 200) => new Response(
  '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">' +
  '<title>预约灵感库 Windows 版</title><main style="max-width:32rem;margin:10vh auto;padding:0 1rem;font:1rem/1.65 system-ui">' +
  content + '</main></html>', {
    status, headers: {
      "content-type": "text/html; charset=utf-8", "cache-control": "no-store",
      "content-security-policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
    },
  },
);

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname !== "/") return new Response(null, { status: 404 });
    if (request.method === "GET") return html(
      '<h1>预约灵感库 Windows 版</h1><p>留下邮箱，收到 Windows 内测邀请或上线通知。</p>' +
      '<form method="post"><p><label>邮箱 <input name="email" type="email" maxlength="254" autocomplete="email" required></label></p>' +
      '<p><label><input type="checkbox" name="test" value="yes"> 我愿意在自己的 Windows 电脑上试用，并反馈安装或转写问题。</label></p>' +
      '<button type="submit">提交预约</button></form><p>邮箱只用于上述通知，不会公开。</p>',
    );
    if (request.method !== "POST") return new Response(null, { status: 405 });
    if (request.headers.get("origin") !== url.origin ||
        !request.headers.get("content-type")?.startsWith("application/x-www-form-urlencoded")) {
      return html("<p>请从预约页面提交表单。</p>", 403);
    }
    const length = Number(request.headers.get("content-length"));
    if (!length || length > 2048) return html("<p>表单太长。</p>", 413);
    const data = new URLSearchParams(await request.text());
    const email = data.get("email")?.trim().toLowerCase() || "";
    if (email.length > 254 || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
      return html('<p>请输入有效邮箱。</p><a href="/">返回预约</a>', 400);
    }
    try {
      await env.WAITLIST.prepare(
        "INSERT INTO windows_waitlist (email, willing_to_test) VALUES (?, ?) " +
        "ON CONFLICT(email) DO UPDATE SET willing_to_test = max(willing_to_test, excluded.willing_to_test)",
      ).bind(email, Number(data.get("test") === "yes")).run();
    } catch {
      return html('<p>暂时无法保存预约，请稍后重试。</p><a href="/">返回预约</a>', 503);
    }
    return html('<h1>预约已收到</h1><p>Windows 版有消息时，我们会通过邮箱通知你。</p>' +
      '<a href="https://github.com/MadsGao/SparKeeps">返回灵感库</a>');
  },
};
