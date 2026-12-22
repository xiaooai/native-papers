from importlib.util import module_from_spec, spec_from_file_location
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest

import publish


spec = spec_from_file_location("sync", publish.ROOT / "server" / "sync.py")
sync = module_from_spec(spec)
spec.loader.exec_module(sync)


class Cloud(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        sync.DB = str(Path(self.folder.name) / 'test.db')
        sync.initialize()

    def request(self, op, status=200, token='a'*64, origin=sync.ORIGIN, **fields):
        raw = json.dumps(dict(op=op, **fields)).encode()
        env = dict(HTTP_ORIGIN=origin, PATH_INFO='/gewu-sync/v1', REQUEST_METHOD='POST',
                   HTTP_AUTHORIZATION='Bearer '+token, CONTENT_TYPE='application/json',
                   CONTENT_LENGTH=str(len(raw)))
        env['wsgi.input'] = BytesIO(raw)
        result = []
        response = sync.application(env, lambda line, headers: result.append(int(line[:3])))
        self.assertEqual(result, [status])
        return json.loads(response[0])

    def test_isolation_and_version_conflict(self):
        self.request('create', 201)
        self.request('create', 409)
        self.request('create', 201, token='b'*64)
        note = dict(kind='notes', version=0, payload='A'*48)
        self.assertEqual(self.request('write', **note), {'version': 1})
        self.request('write', 409, **{**note, 'payload': 'B'*48})
        self.assertEqual(self.request('read', kind='notes', version=0)['payload'], note['payload'])
        self.assertEqual(self.request('read', kind='notes', version=1), {'version': 1})
        self.assertEqual(self.request('read', kind='progress', version=0), {'version': 0})
        self.assertEqual(self.request('read', kind='notes', version=0, token='b'*64), {'version': 0})
        self.request('erase')
        self.request('read', 404, kind='notes', version=0)
        self.request('read', kind='notes', version=0, token='b'*64)

    def test_request_validation(self):
        self.request('create', 403, origin='https://example.org')
        self.request('create', 401, token='bad')
        self.request('read', 400, version=0, kind='other')
        self.request('write', 400, kind='notes', version=True, payload='A'*48)
        self.request('write', 413, kind='progress', version=0, payload='B'*270000)

    def test_embedded_once(self):
        page = publish.with_annotations('<main>译文</main>', 'articles/a.html')
        self.assertEqual(page.count('id="gs-dialog"'), 1)
        self.assertNotIn('/* sync-script */', page)
        self.assertNotIn('gs-dialog', publish.without_annotations(page))
