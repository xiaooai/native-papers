"""从 articles/*.html 生成公开文库。只用 Python 标准库。"""
from datetime import date, datetime, timezone, timedelta
import base64
from html import escape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, urlsplit
from xml.etree import ElementTree as ET
from email.utils import format_datetime
import json
import math
import re
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
SITE = 'https://xiaooai.github.io/native-papers/'
NAME = '格物译丛'
CST = timezone(timedelta(hours=8))


def compact(text):
    return ' '.join(text.split())


class Article(HTMLParser):
    """只读可见文本和常用元数据，不执行文章里的 JavaScript。"""
    def __init__(self):
        super().__init__()
        self.meta = {}
        self.fields = {'title': [], 'h1': [], 'p': []}
        self.active = None
        self.skip = 0
        self.text = []
        self.authors = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ('script', 'style', 'svg', 'noscript', 'template', 'nav', 'math'):
            self.skip += 1
        if self.skip:
            return
        if tag == 'meta':
            name = (attrs.get('name') or attrs.get('property') or '').lower()
            value = (attrs.get('content') or '').strip()
            if value:
                self.meta[name] = value
                if name == 'author':
                    self.authors.append(value)
        if tag in self.fields and not self.fields[tag]:
            self.active = tag

    def handle_endtag(self, tag):
        if tag in ('script', 'style', 'svg', 'noscript', 'template', 'nav', 'math'):
            self.skip = max(0, self.skip - 1)
        if tag == self.active:
            self.active = None

    def handle_data(self, data):
        if self.skip:
            return
        if self.active:
            self.fields[self.active].append(data)
        if self.active != 'title':
            self.text.append(data)


def first_commit(path):
    result = subprocess.run(
        ['git', 'log', '-1', '--diff-filter=A', '--format=%at', '--', path.name],
        cwd=path.parent, capture_output=True, text=True, check=False
    )
    seconds = int(result.stdout.strip() or path.stat().st_mtime)
    return datetime.fromtimestamp(seconds, CST).date().isoformat()


def metadata(path, html):
    doc = Article()
    doc.feed(html)
    doc.close()
    meta = doc.meta
    fields = {key: compact(''.join(val)) for key, val in doc.fields.items()}
    title = fields['title'] or fields['h1'] or path.stem
    source = meta.get('source', '')
    if source and (urlsplit(source).scheme not in ('http', 'https') or not urlsplit(source).hostname):
        raise ValueError(f'{path.name} 的 source 应为完整的原文网址')
    published = meta.get('date') or first_commit(path)
    date.fromisoformat(published)
    tags = [t.strip() for t in re.split('[,，]', meta.get('keywords', '')) if t.strip()]
    text = ''.join(doc.text)
    count = len(re.findall(r'[\u3400-\u9fff]|[a-zA-Z0-9]+', text))
    return {
        'title': title,
        'original': meta.get('original-title', ''),
        'author': ' · '.join(doc.authors),
        'summary': meta.get('description') or fields['p'][:120],
        'url': 'articles/' + quote(path.name),
        'date': published,
        'tags': list(dict.fromkeys(tags)),
        'category': meta.get('category') or (tags[0] if tags else '综合'),
        'source': source,
        'minutes': max(1, math.ceil(count / 390)),
        'featured': meta.get('featured') == 'true',
    }


def library_controls(html, entry):
    # 只给线上副本加入口。独立 HTML 文件仍可下载、双击阅读。
    original = './' + entry['url'].split('/', 1)[1]
    controls = (
        f'<a href="../index.html" aria-label="返回{NAME}" style="white-space:nowrap;font-weight:600">← {NAME}</a>'
        '<span class="divider"></span>'
        '<a href="' + original + '" download title="保存为独立 HTML" style="white-space:nowrap">下载</a>'
    )
    if '<!--LIBRARY-->' in html:
        html = html.replace('<!--LIBRARY-->', controls, 1)
    else:
        back = ('<a href="../index.html" style="position:fixed;left:18px;bottom:18px;z-index:99;'
                'padding:8px 14px;border-radius:8px;background:#163c9f;color:white;'
                f'text-decoration:none;font:14px/1.5 sans-serif">← {NAME}</a>')
        html = re.sub(r'</body\s*>', lambda m: back + m.group(), html, count=1, flags=re.I)
    return with_annotations(html, entry['url'])


def without_annotations(html):
    """重新收录已下载的译文时，去掉旧工具，避免重复安装或计入阅读时长。"""
    for part in ('style', 'ui'):
        start, end = f'<!--gw-{part}-->', f'<!--/gw-{part}-->'
        prefix, found, rest = html.partition(start)
        if found and end in rest:
            html = prefix + rest.partition(end)[2]
    return html


def sync_controls():
    base = ROOT / 'scripts'
    template = (base / 'sync.html').read_text(encoding='utf-8')
    return template.replace('/* sync-script */', (base / 'sync.js').read_text(encoding='utf-8'))


def with_annotations(html, url):
    """将标注工具内嵌在发布的 HTML 中，单页下载后仍可使用。"""
    component = (ROOT / 'scripts' / 'annotations.html').read_text(encoding='utf-8')
    component = component.replace('<!--gewu-sync-->', sync_controls())
    style, controls = component.split('<!--controls-->', 1)
    for part, tag, content in [('style', 'head', style), ('ui', 'body', controls)]:
        start, end = f'<!--gw-{part}-->', f'<!--/gw-{part}-->'
        block = start + content.replace('__ARTICLE_URL__', escape(url)) + end
        close = 0 if tag == 'head' else len(html)
        for match in re.finditer(rf'</{tag}\s*>', html, re.I):
            close = match.start()
        html = html[:close] + block + html[close:]
    return html


def rss(entries):
    rss = ET.Element('rss', version='2.0')
    channel = ET.SubElement(rss, 'channel')
    for key, value in [('title', NAME), ('link', SITE), ('description', '论文、长文、书信与杂志的中文译本'), ('language', 'zh-CN')]:
        ET.SubElement(channel, key).text = value
    for entry in entries[:30]:
        item = ET.SubElement(channel, 'item')
        for key in ('title', 'link', 'guid', 'description', 'pubDate'):
            when = datetime.fromisoformat(entry['date']).replace(tzinfo=CST)
            value = {'title': entry['title'], 'description': escape(entry['summary']),
                     'pubDate': format_datetime(when)}.get(key, SITE + entry['url'])
            ET.SubElement(item, key).text = value
    return ET.tostring(rss, encoding='utf-8', xml_declaration=True)


def web_copy(page, out, filename):
    """在线按需读取课件图片，下载版仍为完整单文件。"""
    start = '<script id="slide-images" type="application/json">'
    before, found, rest = page.partition(start)
    if not found:
        return page
    data, end, after = rest.partition('</script>')
    decks = json.loads(data)
    assets = out / 'slides' / Path(filename).stem
    assets.mkdir(parents=True, exist_ok=True)
    for deck, images in enumerate(decks.values(), 1):
        for i, url in enumerate(images):
            prefix, _, payload = url.partition(',')
            if prefix != 'data:image/webp;base64':
                raise ValueError(f'{filename} 课件图片格式错误')
            image = assets / f'{deck}-{i+1}.webp'
            image.write_bytes(base64.b64decode(payload, validate=True))
            images[i] = '../' + image.relative_to(out).as_posix()
    downloads = out / 'downloads'
    downloads.mkdir(exist_ok=True)
    (downloads / filename).write_text(page, encoding='utf-8')
    name = quote(filename)
    before = before.replace(f'href="./{name}" download', f'href="../downloads/{name}" download', 1)
    return before + start + json.dumps(decks) + end + after


def build():
    out = ROOT / 'dist'
    source = ROOT / 'articles'
    entries = []
    (out / 'articles').mkdir(parents=True, exist_ok=True)
    for path in sorted(source.iterdir()):
        if not path.is_file() or path.is_symlink() or path.name.startswith('.') or path.suffix.lower() != '.html':
            continue
        raw = without_annotations(path.read_text(encoding='utf-8-sig'))
        entry = metadata(path, raw)
        entries.append(entry)
        page = web_copy(library_controls(raw, entry), out, path.name)
        (out / 'articles' / path.name).write_text(page, encoding='utf-8')
        print(entry['date'], entry['title'], entry['minutes'], '分钟')
    if not entries:
        raise ValueError('articles 目录里没有 HTML 文章')
    entries.sort(key=lambda a: (a['date'], a['url']), reverse=True)
    page = (ROOT / 'index.html').read_text(encoding='utf-8')
    page = page.replace('<!--gewu-sync-->', sync_controls())
    data = json.dumps(entries, ensure_ascii=False, separators=(',', ':')).replace('<', r'\u003c')
    page = re.sub(r'<!--catalog-->.*?<!--/catalog-->', lambda _: '<!--catalog-->' + data + '<!--/catalog-->', page, count=1, flags=re.S)
    fallback = ''.join(f'<p><a href="{a["url"]}">{escape(a["title"])}</a></p>' for a in entries)
    if data not in page or '<!--links-->' not in page:
        raise ValueError('首页缺少目录或链接占位符')
    page = page.replace('<!--links-->', fallback)
    (out / 'index.html').write_text(page, encoding='utf-8')
    (out / 'feed.xml').write_bytes(rss(entries))
    if (ROOT / 'guide.html').exists():
        shutil.copyfile(ROOT / 'guide.html', out / 'guide.html')
    (out / '404.html').write_text(f'<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>未找到文章 · {NAME}</title><main style="margin:16vh auto;max-width:540px"><h1>未找到这篇文章</h1><a href="{SITE}">返回{NAME}</a></main></html>', encoding='utf-8')
    print(f'已生成 {len(entries)} 篇文章。')


if __name__ == '__main__':
    build()
