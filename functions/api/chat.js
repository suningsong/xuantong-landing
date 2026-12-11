/**
 * Cloudflare Pages Function: /api/chat
 * 作用：代理 DeepSeek API，API Key 只存在于 Cloudflare 环境变量中，不进入前端代码。
 * 部署：本文件位于仓库根目录 functions/api/chat.js，CF Pages 会自动识别并生成 /api/chat 路由。
 * 配置：Cloudflare Dashboard -> Pages 项目 -> Settings -> Environment variables
 *       添加 DEEPSEEK_API_KEY（值填真实 key，勾选 Encrypt）
 */
export async function onRequestPost(context) {
  const { request, env } = context;

  const key = env.DEEPSEEK_API_KEY;
  if (!key) {
    return new Response(
      JSON.stringify({
        error: {
          message: '服务尚未配置：Cloudflare 环境变量 DEEPSEEK_API_KEY 未设置，请联系站长。',
          type: 'server_misconfig'
        }
      }),
      {
        status: 503,
        headers: { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' }
      }
    );
  }

  let bodyText;
  try {
    bodyText = await request.text();
    JSON.parse(bodyText);
  } catch (e) {
    return new Response(
      JSON.stringify({ error: { message: '请求体格式错误', type: 'bad_request' } }),
      { status: 400, headers: { 'Content-Type': 'application/json; charset=utf-8' } }
    );
  }

  let upstream;
  try {
    upstream = await fetch('https://api.deepseek.com/v1/chat/completions', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Authorization': 'Bearer ' + key
      },
      body: bodyText
    });
  } catch (e) {
    return new Response(
      JSON.stringify({ error: { message: '上游服务连接失败，请稍后重试', type: 'upstream_unreachable' } }),
      { status: 502, headers: { 'Content-Type': 'application/json; charset=utf-8' } }
    );
  }

  // 原样透传（兼容流式与非流式响应）
  const headers = new Headers();
  const ct = upstream.headers.get('content-type') || 'application/json; charset=utf-8';
  headers.set('Content-Type', ct);
  headers.set('Cache-Control', 'no-store');
  if (ct.includes('text/event-stream')) {
    headers.set('Connection', 'keep-alive');
  }

  return new Response(upstream.body, {
    status: upstream.status,
    headers
  });
}

// 非 POST 请求给出明确提示，避免暴露任何内部信息
export async function onRequestGet() {
  return new Response(
    JSON.stringify({ error: { message: 'Method Not Allowed', type: 'method_not_allowed' } }),
    { status: 405, headers: { 'Content-Type': 'application/json; charset=utf-8' } }
  );
}
