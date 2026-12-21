// Deterministic stand-in for the FastAPI service, used only by the Playwright tests.
// It serves the two routes the homepage needs and can be switched between states:
//   POST /__control?mode=ready|not_ready|down
// In "down" mode the server destroys every connection, like an unreachable API.
import { createServer } from 'node:http';

const port = Number(process.env.STUB_API_PORT ?? 18080);
let mode = 'ready';

const server = createServer((request, response) => {
  const url = new URL(request.url ?? '/', `http://127.0.0.1:${port}`);

  if (url.pathname === '/__control') {
    const next = url.searchParams.get('mode');
    if (next === 'ready' || next === 'not_ready' || next === 'down') {
      mode = next;
      response.writeHead(204).end();
    } else {
      response.writeHead(400).end();
    }
    return;
  }
  if (url.pathname === '/__health') {
    response.writeHead(200).end('ok');
    return;
  }
  if (mode === 'down') {
    request.socket.destroy();
    return;
  }

  const json = (status, body) => {
    response.writeHead(status, {
      'content-type': 'application/json',
      'x-request-id': request.headers['x-request-id'] ?? 'stub',
    });
    response.end(JSON.stringify(body));
  };

  if (url.pathname === '/health/ready') {
    json(mode === 'ready' ? 200 : 503, { status: mode === 'ready' ? 'ready' : 'not_ready' });
  } else if (url.pathname === '/health/live') {
    json(200, { status: 'ok' });
  } else if (url.pathname === '/api/v1/version') {
    json(200, { service: 'futverso-api', version: '0.1.0', commit: 'unknown' });
  } else if (url.pathname === '/api/v1/html-probe') {
    // Misbehaving upstream: the proxy must refuse to relay HTML on the web origin.
    response.writeHead(200, { 'content-type': 'text/html' });
    response.end('<script>document.title = "pwned"</script>');
  } else {
    json(404, { detail: 'not found' });
  }
});

server.listen(port, '127.0.0.1', () => {
  console.log(`stub API listening on http://127.0.0.1:${port}`);
});
