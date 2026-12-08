#!/usr/bin/env python3
"""Validate a release image against synthetic data in disposable local containers."""
import argparse
import base64
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import socket
import sqlite3
import struct
import subprocess
import tempfile
import time
import urllib.request
import uuid
import wave
from contextlib import contextmanager


def docker(*args):
    return subprocess.check_output(['docker', *map(str, args)], text=True).strip()


def wait_http(url):
    for _ in range(90):
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                return response.read()
        except OSError:
            time.sleep(1)
    raise RuntimeError('Image did not become HTTP-ready')


@contextmanager
def running(image, data):
    name = 'rdio-ota-verify-' + uuid.uuid4().hex[:12]
    docker('run', '-d', '--platform', 'linux/amd64', '--name', name,
           '--user', f'{os.getuid()}:{os.getgid()}',
           '-p', '127.0.0.1::3000', '-v', f'{data}:/app/data', image)
    try:
        port = int(docker('port', name, '3000/tcp').rsplit(':', 1)[1])
        base = f'http://127.0.0.1:{port}'
        wait_http(base + '/')
        yield name, base, port
    except BaseException:
        print(docker('logs', name), flush=True)
        raise
    finally:
        docker('stop', '-t', '10', name)
        docker('rm', '-v', name)


class WebSocket:
    """Minimal local test client; no credentials or production connections."""
    def __init__(self, port):
        self.sock = socket.create_connection(('127.0.0.1', port), timeout=15)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f'GET / HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n'
                           f'Upgrade: websocket\r\nConnection: Upgrade\r\n'
                           f'Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n').encode())
        header = bytearray()
        while not header.endswith(b'\r\n\r\n'):
            header += self.read(1)
        assert header.startswith(b'HTTP/1.1 101'), header
        expected = base64.b64encode(hashlib.sha1((key + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest())
        assert expected.lower() in bytes(header).lower(), 'Bad websocket accept'

    def read(self, length):
        data = bytearray()
        while len(data) < length:
            part = self.sock.recv(length - len(data))
            if not part:
                raise RuntimeError('Websocket closed')
            data += part
        return bytes(data)

    def send(self, value, opcode=1):
        payload = json.dumps(value).encode() if opcode == 1 else value
        mask = os.urandom(4)
        length = len(payload)
        size = bytes([length | 128]) if length < 126 else b'\xfe' + struct.pack('!H', length)
        self.sock.sendall(bytes([128 | opcode]) + size + mask + bytes(v ^ mask[i % 4] for i, v in enumerate(payload)))

    def until(self, command, predicate=lambda payload: True):
        deadline = time.monotonic() + 30
        message = bytearray()
        while time.monotonic() < deadline:
            first, second = self.read(2)
            size = second & 127
            if size == 126:
                size = struct.unpack('!H', self.read(2))[0]
            elif size == 127:
                size = struct.unpack('!Q', self.read(8))[0]
            assert size < 16_000_000
            payload = self.read(size)
            opcode = first & 15
            if opcode == 9:
                self.send(payload, 10)
                continue
            if opcode == 8:
                raise RuntimeError('Websocket close frame')
            if opcode not in (0, 1):
                continue
            message += payload
            if not first & 128:
                continue
            decoded = json.loads(message)
            message.clear()
            if decoded[0] == command and len(decoded) > 1 and predicate(decoded[1]):
                return decoded[1]
        raise RuntimeError(f'No matching {command} message')

    def close(self):
        self.sock.close()


def tone():
    stream = io.BytesIO()
    with wave.open(stream, 'wb') as wav:
        wav.setparams((1, 2, 8000, 0, 'NONE', 'not compressed'))
        wav.writeframes(b''.join(struct.pack('<h', int(8000 * math.sin(2 * math.pi * 440 * i / 8000))) for i in range(4000)))
    return stream.getvalue()


def snapshot(db):
    tables = ['systems', 'talkgroups', 'units', 'apikeys', 'options', 'accesses', 'groups', 'tags']
    return {table: db.execute(f'SELECT * FROM "{table}" ORDER BY 1').fetchall() for table in tables}


def seed_legacy(path):
    with sqlite3.connect(path) as db:
        assert 'otaAlias' not in [row[1] for row in db.execute('PRAGMA table_info(callUnits)')]
        db.execute('INSERT INTO tags(tagId,label) VALUES(900001,?)', ('Test tag',))
        db.execute('INSERT INTO systems(systemId,systemRef,label) VALUES(900001,1,?)', ('Test system',))
        db.execute('INSERT INTO talkgroups(talkgroupId,systemId,tagId,talkgroupRef,label,name) VALUES(900001,900001,900001,10,?,?)', ('Dispatch', 'Dispatch'))
        db.execute('INSERT INTO units(unitId,systemId,unitRef,label) VALUES(900001,900001,123,?)', ('Curated Medic',))
        db.execute('INSERT INTO apikeys(ident,key,systems) VALUES(?,?,?)', ('Local smoke test', 'ota-local-smoke-only', '*'))
        db.execute('INSERT INTO options(key,value) VALUES(?,?)', ('audioConversion', '1'))
        db.execute('INSERT INTO calls(callId,audio,audioFilename,audioMime,systemId,talkgroupId,timestamp) VALUES(900001,?,?,?,?,?,?)',
                   (tone(), 'legacy.wav', 'audio/wav', 900001, 900001, int((time.time() - 60) * 1000)))
        db.execute('INSERT INTO callUnits(callId,offset,unitRef) VALUES(900001,0,123)')
        db.commit()
        return snapshot(db), db.execute('SELECT * FROM calls WHERE callId=900001').fetchone()


def upload(base):
    boundary = 'ota-smoke-' + uuid.uuid4().hex
    fields = {'key': 'ota-local-smoke-only', 'system': '1', 'talkgroup': '10',
              'dateTime': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
              'units': json.dumps([{'id': 123, 'offset': 0, 'otaAlias': "Medic O'Brien / Médic"},
                                   {'id': 456, 'offset': 0.25, 'otaAlias': 'Engine 4'}])}
    body = bytearray()
    for name, value in fields.items():
        body += f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
    body += f'--{boundary}\r\nContent-Disposition: form-data; name="audio"; filename="tone.wav"\r\nContent-Type: audio/wav\r\n\r\n'.encode()
    body += tone() + f'\r\n--{boundary}--\r\n'.encode()
    request = urllib.request.Request(base + '/api/call-upload', data=bytes(body), headers={'Content-Type': f'multipart/form-data; boundary={boundary}'})
    with urllib.request.urlopen(request, timeout=10) as response:
        assert response.status == 200 and b'imported successfully' in response.read()


def verify_web(base, epoch):
    html = wait_http(base + '/').decode()
    assert wait_http(base + '/admin').decode() == html
    assets = re.findall(r'(?:src|href)="([^"\s]+\.(?:js|css))"', html)
    assert assets
    for asset in assets:
        body = wait_http(base + '/' + asset.removeprefix('./'))
        assert body and not body.lstrip().startswith(b'<!DOCTYPE')
    manifest = json.loads(wait_http(base + '/ngsw.json'))
    assert manifest['timestamp'] == epoch * 1000
    for asset, digest in manifest['hashTable'].items():
        assert hashlib.sha1(wait_http(base + '/' + asset.removeprefix('./'))).hexdigest() == digest, asset
    print(f'PASS: embedded main/admin, JS/CSS and {len(manifest["hashTable"])} service-worker asset hashes', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image')
    parser.add_argument('--previous-image', required=True)
    parser.add_argument('--source-epoch', type=int, required=True)
    parser.add_argument('--revision', required=True)
    args = parser.parse_args()
    info = json.loads(docker('image', 'inspect', args.image))[0]
    assert (info['Os'], info['Architecture']) == ('linux', 'amd64')
    assert info['Config']['Labels']['org.opencontainers.image.revision'] == args.revision
    assert info['Config']['Labels']['org.opencontainers.image.source'] == 'https://github.com/jamie75/rdio-scanner'
    subprocess.run(['docker', 'pull', '--platform', 'linux/amd64', args.previous_image], check=True, stdout=subprocess.DEVNULL)
    with tempfile.TemporaryDirectory(prefix='rdio-ota-smoke-') as directory:
        data = Path(directory)
        with running(args.previous_image, data):
            pass
        path = data / 'rdio-scanner.db'
        protected, legacy = seed_legacy(path)
        with running(args.image, data) as (container, base, port):
            verify_web(base, args.source_epoch)
            docker('exec', container, 'sh', '-ec', 'test -s /etc/mime.types; test -s /etc/ssl/certs/ca-certificates.crt; test -f /usr/share/zoneinfo/America/New_York')
            with sqlite3.connect(path) as db:
                assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
                assert not db.execute('PRAGMA foreign_key_check').fetchall()
                assert snapshot(db) == protected
                assert db.execute('SELECT * FROM calls WHERE callId=900001').fetchone() == legacy
                assert db.execute('SELECT otaAlias FROM callUnits WHERE callId=900001').fetchone()[0] == ''
            ws = WebSocket(port)
            try:
                ws.send(['CFG'])
                config = ws.until('CFG')
                ws.send(['LFM', {'1': {'10': True}}])
                assert ws.until('LFM') is True
                ws.send(['CAL', 900001])
                old = ws.until('CAL', lambda call: call['id'] == 900001)
                assert old['sources'] == [{'pos': 0, 'src': 123}]
                upload(base)
                live = ws.until('CAL', lambda call: call['id'] != 900001)
                expected = [{'pos': 0, 'src': 123, 'otaAlias': "Medic O'Brien / Médic"},
                            {'pos': 0.25, 'src': 456, 'otaAlias': 'Engine 4'}]
                assert live['sources'] == expected
                assert live['audioType'] == 'audio/mp4' and live['audioName'] == 'tone.m4a'
                encoded_audio = bytes(live['audio']['data'])
                assert b'ftyp' in encoded_audio[:32]
                # Decode the actual uploaded/converted recording with runtime ffmpeg.
                subprocess.run(['docker', 'exec', '-i', container, 'ffmpeg', '-v', 'error', '-i', 'pipe:0', '-f', 'null', '-'], input=encoded_audio, check=True, stdout=subprocess.DEVNULL)
                ws.send(['CAL', live['id']])
                replay = ws.until('CAL', lambda call: call['id'] == live['id'])
                assert replay['sources'] == expected and replay['audio'] == live['audio']
                with sqlite3.connect(path) as db:
                    assert snapshot(db) == protected, 'Curated/configuration data changed'
                    assert db.execute('SELECT * FROM calls WHERE callId=900001').fetchone() == legacy
                    assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
                print('PASS: legacy migration, preserved configuration/audio, OTA live+replay, curated isolation and actual upload AAC conversion', flush=True)
            finally:
                ws.close()
        # A second start exercises idempotence on an already-migrated database.
        with running(args.image, data):
            with sqlite3.connect(path) as db:
                assert snapshot(db) == protected
                assert db.execute('SELECT count(*) FROM calls').fetchone()[0] == 2
        # Rollback runs the previous executable against the migrated database.
        with running(args.previous_image, data) as (_, _, port):
            ws = WebSocket(port)
            try:
                ws.send(['CAL', live['id']])
                replay = ws.until('CAL', lambda call: call['id'] == live['id'])
                assert len(replay['sources']) == 2
                assert all('otaAlias' not in source for source in replay['sources'])
            finally:
                ws.close()
        with sqlite3.connect(path) as db:
            assert snapshot(db) == protected
            assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
            assert not db.execute('PRAGMA foreign_key_check').fetchall()
        print('PASS: repeated startup and previous-image rollback preserve migrated data; old UI omits OTA text', flush=True)


if __name__ == '__main__':
    main()
