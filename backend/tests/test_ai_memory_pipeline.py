"""Real HTTP FastAPI subprocess + real SQLite + intercepted Groq HTTP boundary.

Only synthetic test facts; no real provider requests or user databases.
"""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import threading
import time

import httpx
import pytest

from app.chat_memory import bounded_facts


@pytest.fixture
def pipeline(tmp_path):
    received = []
    class Groq(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            received.append(payload)
            text = payload["messages"][-1]["content"]
            decision = {"action": "NONE", "fact": None, "category": None, "evidence": [],
                        "record": None, "requires_clarification": False}
            # Synthetic model decision at the HTTP boundary, not production extraction.
            if text.startswith("I use "):
                decision = {"action": "SAVE", "fact": text, "category": "fact",
                    "evidence": [{"message_id": "current", "start": 0, "end": len(text)}],
                    "record": None, "requires_clarification": False}
            content = json.dumps({"reply": "Here is the answer using supplied context.",
                                  "decisions": {"proposals": [decision]}})
            body = json.dumps({"choices": [{"message": {"content": content}, "finish_reason": "stop"}]}).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    groq = ThreadingHTTPServer(('127.0.0.1', 0), Groq)
    thread = threading.Thread(target=groq.serve_forever, daemon=True)
    thread.start()
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    env = os.environ.copy()
    for name in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy'):
        env.pop(name, None)  # Mock provider is loopback; no external network is used.
    env.update(GROQ_API_KEY='synthetic-transport-test', B7_MEMORY_DIR=str(tmp_path / 'memory'),
               B7_ALLOW_INSECURE_MEMORY_HTTP='1', B7_MEMORY_DIAGNOSTICS='1')
    bootstrap = ("import sys; from app import provider; provider.API_URL=sys.argv[1]; "
                 "import uvicorn; uvicorn.run('app.main:app', host='127.0.0.1', port=int(sys.argv[2]), "
                 "proxy_headers=False, log_level='error')")
    processes = []
    client = httpx.Client(base_url=f'http://127.0.0.1:{port}', trust_env=False, timeout=10)
    def start():
        process = subprocess.Popen([sys.executable, '-c', bootstrap,
            f'http://127.0.0.1:{groq.server_port}/chat/completions', str(port)],
            cwd=Path(__file__).resolve().parents[1], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        processes.append(process)
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and process.poll() is None:
            try:
                if client.get('/health').status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(.05)
        raise AssertionError('Isolated FastAPI subprocess failed to start')
    def restart():
        processes[-1].terminate()
        processes[-1].wait(timeout=10)
        start()
    start()
    token = 'r' * 43
    headers = {'X-B7-Device-Token': token}
    auth = {'Authorization': 'Bearer ' + token}
    def chat(text, *, context='a', identity=token, history=None):
        return client.post('/chat', headers={'X-B7-Device-Token': identity}, json={
            'message': text, 'conversation_id': 'chat-' + context * 32, 'history': history or [],
            'behavior': {'history_retention': 'off'}})
    try:
        yield client, chat, auth, received, restart, tmp_path / 'memory'
    finally:
        client.close()
        for process in processes:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)
        groq.shutdown()
        groq.server_close()
        thread.join(timeout=5)


def memory_block(payload):
    blocks = [m for m in payload['messages'] if m['role'] == 'system' and m['content'].startswith('Verified persistent user facts')]
    return json.loads(blocks[0]['content'].split('\n', 1)[1]) if blocks else []


def test_automatic_save_real_http_restart_management_and_future_context(pipeline):
    client, chat, auth, captured, restart, _ = pipeline
    fact = 'I use OpenSCAD for mechanical prototypes.'
    saved = chat(fact)
    assert saved.status_code == 200
    assert saved.json()['memory_write']['level'] == 1
    assert len(captured) == 1
    assert 'response_format' not in captured[-1]
    listing = client.post('/memory/search', headers=auth, json={'level': 1}).json()
    assert listing['items'][0]['text'] == fact
    restart()
    chat('What do I use for mechanical prototypes?', context='b', history=[])
    assert {'text': fact} in memory_block(captured[-1])
    assert len(captured) == 2


@pytest.mark.parametrize('fact,question', [
    ('My favorite snack is popcorn', 'What are my food preferences?'),
    ('I use Blender for modeling', 'What do I use for modeling?'),
    ('I am working on an orbital simulator', 'What projects am I working on?'),
    ('I want to finish a short film', 'What goals am I trying to achieve?'),
    ('I prefer quiet workspaces', 'What are my preferences?'),
])
def test_restart_empty_history_delivers_persistent_data_to_groq_request(pipeline, fact, question):
    client, chat, auth, captured, restart, _ = pipeline
    saved = chat('Remember this: ' + fact)
    assert saved.status_code == 200 and saved.json()['memory_write']['id'] > 0
    assert not captured  # Explicit commands are server-owned, not model-generated receipts.
    restart()
    response = chat(question, context='b', history=[])
    assert response.status_code == 200
    assert captured[-1]['messages'][-1]['content'] == question
    assert {'text': fact} in memory_block(captured[-1])
    assert 'retrieved_count' in captured[-1]['messages'][0]['content']
    assert 'SQLite' not in captured[-1]['messages'][0]['content']
    assert 'synthetic-transport-test' not in json.dumps(captured)
    assert 'r' * 43 not in json.dumps(captured)
    assert client.post('/memory/search', headers=auth, json={}).json()['total'] == 1


def test_verified_outcome_corrections_deletion_expiry_isolation(pipeline):
    client, chat, auth, captured, restart, root = pipeline
    saved = chat('Remember this: I use Blender for modeling').json()
    memory_id = saved['memory_write']['id']
    chat('What do I use for modeling?')
    assert '"status": "committed"' in captured[-1]['messages'][0]['content']
    chat(f'Correct {memory_id}: I use Krita for modeling')
    chat('What do I use for modeling?')
    assert memory_block(captured[-1]) == [{'text': 'I use Krita for modeling'}]
    assert 'Blender' not in json.dumps(captured[-1])
    chat('What do I use for modeling?', identity='s' * 43)
    assert not memory_block(captured[-1])
    chat(f'Forget {memory_id}')
    chat('What do I use for modeling?', history=[{'role': 'user', 'content': 'I use Blender for modeling'}])
    assert not memory_block(captured[-1]) and 'Blender' not in json.dumps(captured[-1])
    expired = chat('Remember this: I prefer quiet workspaces').json()['memory_write']['id']
    # Advance stored expiry in isolated test data, without sleeping 24 hours.
    from app.chat_memory import ChatMemory
    with sqlite3.connect(root / ChatMemory.owner('r' * 43) / 'memory.sqlite3') as db:
        db.execute("UPDATE memories SET expires_at='2000-01-01T00:00:00+00:00' WHERE id=?", (expired,))
    chat('What are my preferences?')
    assert not memory_block(captured[-1])


def test_persistent_context_is_separate_from_untrusted_history_and_token_bounded(pipeline):
    _, chat, _, captured, _, _ = pipeline
    chat('Remember this: I prefer quiet workspaces')
    chat('What are my preferences?', history=[{'role': 'assistant', 'content': 'I cannot access memory.'}])
    assert not any(m['content'] == 'I cannot access memory.' for m in captured[-1]['messages'])  # history off
    block = memory_block(captured[-1])
    assert block and len(json.dumps(block, ensure_ascii=False).encode()) <= 2048


def test_context_budget_is_enforced_for_unicode_and_json_escapes():
    facts = [{'text': ('\\\"\n' * 500)}, {'text': '月' * 500}, {'text': 'x' * 500}]
    bounded = bounded_facts(facts)
    assert len(bounded) <= 3
    assert len(json.dumps(bounded, ensure_ascii=False).encode()) <= 2048
