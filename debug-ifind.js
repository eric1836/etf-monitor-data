const fs = require('fs');
const https = require('https');
const cfg = JSON.parse(fs.readFileSync('mcp_config.json', 'utf-8'));
console.log('token长度:', (cfg.auth_token||'').length, '前8字符:', (cfg.auth_token||'').slice(0,8));
const payload = JSON.stringify({jsonrpc:'2.0', id:1, method:'initialize', params:{protocolVersion:'2025-03-26', capabilities:{}, clientInfo:{name:'http-client', version:'1.0.0'}}});
const req = https.request({hostname:'api-mcp.51ifind.com', port:8643, path:'/ds-mcp-servers/hexin-ifind-ds-fund-mcp', method:'POST', headers:{'Content-Type':'application/json','Accept':'application/json, text/event-stream','Authorization':cfg.auth_token}}, res => {
  console.log('HTTP状态:', res.statusCode);
  console.log('响应头 Mcp-Session-Id:', res.headers['mcp-session-id'] || '(无)');
  let d=''; res.on('data', c=>d+=c); res.on('end', ()=>console.log('响应体前500:', d.slice(0,500)));
});
req.on('error', e=>console.log('连接错误:', e.message));
req.write(payload); req.end();
