from pathlib import Path
import tempfile
import unittest
from xml.etree import ElementTree as ET

import publish


class Catalog(unittest.TestCase):
    def test_course_images(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            page = ('<a href="./course.html" download>下载</a>'
                    '<script id="slide-images" type="application/json">'
                    '{"1":["data:image/webp;base64,YQ=="],'
                    '"2":["data:image/webp;base64,Yg=="]}</script>')
            online = publish.web_copy(page, out, 'course.html')
            self.assertIn('../downloads/course.html', online)
            self.assertIn('../slides/course/2-1.webp', online)
            self.assertNotIn('base64', online)
            self.assertEqual((out / 'slides/course/1-1.webp').read_bytes(), b'a')
            self.assertEqual((out / 'slides/course/2-1.webp').read_bytes(), b'b')
            self.assertEqual((out / 'downloads/course.html').read_text(), page)
            self.assertEqual(publish.web_copy('<p>正文</p>', out, 'other.html'), '<p>正文</p>')

    def test_authors(self):
        raw = '''<title>读论文</title><meta name="author" content="Jürgen Schmidhuber">
        <meta name="author" content="Fei-Fei Li"><meta name="date" content="2026-12-16">
        <meta name="keywords" content="机器学习, 机器人学，机器学习">
        <p>第一段</p>'''
        a = publish.metadata(Path('带 空格.html'), raw)
        self.assertEqual(a['author'], 'Jürgen Schmidhuber · Fei-Fei Li')
        self.assertEqual(a['summary'], '第一段')
        self.assertIn('%20', a['url'])
        self.assertEqual(a['tags'], ['机器学习', '机器人学'])
        self.assertEqual(a['category'], '机器学习')
        self.assertEqual(ET.fromstring(publish.rss([a])).findtext('./channel/item/title'), a['title'])

    def test_shelf(self):
        raw = '''<title>一期杂志</title><meta name="date" content="2026-12-16">
        <meta name="category" content=" 商业与投资 "><meta name="keywords" content="杂志,人工智能">'''
        a = publish.metadata(Path('issue.html'), raw)
        self.assertEqual(a['category'], '商业与投资')
        self.assertEqual(a['tags'], ['杂志', '人工智能'])

    def test_plain_html(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp, '经典译文.html')
            p.write_text('<h1>标题</h1><p>无需配置</p>', encoding='utf-8')
            a = publish.metadata(p, p.read_text(encoding='utf-8'))
            self.assertEqual((a['title'], a['author'], a['summary']), ('标题', '', '无需配置'))
            self.assertEqual(a['category'], '综合')
            self.assertEqual(publish.metadata(p, '<p>仅有正文</p>')['title'], p.stem)

    def test_invalid_source(self):
        with self.assertRaises(ValueError):
            publish.metadata(Path('test.html'), '<meta name="source" content="javascript:void(0)">')

    def test_annotation_controls(self):
        html = ('<!doctype html><HTML><HEAD><title>İ 读论文</title></HEAD>'
                '<BODY><!--LIBRARY--><main><p>选中这句。</p></main></BODY></HTML>')
        url = 'articles/%E8%AF%BB.html'
        page = publish.library_controls(html, {'url': url})
        self.assertIn('data-article="' + url + '"', page)
        self.assertIn('<!--/gw-style--></HEAD>', page)
        self.assertIn('<!--/gw-ui--></BODY>', page)
        self.assertEqual(page.count('id="gw-toggle"'), 1)
        self.assertIn('download title="保存为独立 HTML"', page)
        clean = publish.without_annotations(page)
        self.assertNotIn('gw-notes', clean)
        self.assertEqual(publish.with_annotations(clean, url), page)

    def test_annotation_fragment(self):
        fragment = '<p>不带模板的 HTML 也能标注</p>'
        page = publish.with_annotations(fragment, 'articles/test.html')
        self.assertIn('id="gw-panel"', page)
        self.assertEqual(publish.without_annotations(page), fragment)
