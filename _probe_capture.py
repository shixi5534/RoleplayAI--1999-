import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer

LOG = r"C:\Users\Lenovo\WorkBuddy\2026-07-27-16-45-03\roleplay-ai\_probe_bodies.jsonl"

class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def do_POST(self):
        n = int(self.headers.get('Content-Length') or 0)
        raw = self.rfile.read(n)
        try:
            obj = json.loads(raw)
        except Exception:
            obj = {"_raw": raw.decode('utf-8', 'replace')}
        with open(LOG, 'a', encoding='utf-8') as f:
            f.write(json.dumps({"path": self.path, "body": obj}, ensure_ascii=False) + "\n")
        stream = obj.get('stream') is True
        if stream:
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.end_headers()
            for piece in ['CAPTURED']:
                frame = {"id":"x","object":"chat.completion.chunk","choices":[{"index":0,"delta":{"content":piece},"finish_reason":None}]}
                self.wfile.write(("data: " + json.dumps(frame, ensure_ascii=False) + "\n\n").encode())
            done = {"id":"x","object":"chat.completion.chunk","choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}
            self.wfile.write(("data: " + json.dumps(done) + "\n\n").encode())
            self.wfile.write(b"data: [DONE]\n\n")
        else:
            body = {"id":"x","object":"chat.completion","choices":[{"index":0,"message":{"role":"assistant","content":"CAPTURED"},"finish_reason":"stop"}],"usage":{"prompt_tokens":1,"completion_tokens":1,"total_tokens":2}}
            out = json.dumps(body).encode()
            self.send_response(200)
            self.send_header('Content-Type','application/json')
            self.send_header('Content-Length', str(len(out)))
            self.end_headers()
            self.wfile.write(out)

HTTPServer(('127.0.0.1', 7899), H).serve_forever()
