"""Local smoke test for the packed site. Only loopback, no installer execution."""
from pathlib import Path
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
import zipfile,hashlib
from playwright.sync_api import sync_playwright

root=Path(__file__).resolve().parent
dist=root/'dist'
site=dist/'server'
expected='aa5121dce1505ee7b35b923dc005be4db3994dbbeb8d8a832ab364ed61b9e858'
def hash_file(f):
    h=hashlib.sha256()
    for chunk in iter(lambda:f.read(1024*1024),b''):h.update(chunk)
    return h.hexdigest()
with zipfile.ZipFile(dist/'SourceLoom-Stats-Update.zip') as patch:
    assert len(patch.namelist())==7
    for path in patch.namelist():
        assert path.startswith('SourceLoom/') and 'assets/' not in path
        assert patch.read(path)==(root/'public'/path.split('/',1)[1]).read_bytes()
with zipfile.ZipFile(dist/'SourceLoom-Web-Aliyun.zip') as archive:
    for path in archive.namelist():
        if path.endswith('/'):continue
        with archive.open(path) as a,(site/path).open('rb') as b:assert hash_file(a)==hash_file(b)
    html=archive.read('index.html')
    assert html==(root/'public/index.html').read_bytes()
    assert html.count(b'href="./assets/SourceLoom_0.12.0_x64-setup.exe"')==2
    assert b'github.com/JunyangLian/SourceLoom/releases/download/' not in html
    with (root/'public/assets/SourceLoom_0.12.0_x64-setup.exe').open('rb') as f:assert hash_file(f)==expected
class Handler(SimpleHTTPRequestHandler):
    def do_POST(self):
        if self.path=='/admin/event.php':
            self.rfile.read(int(self.headers.get('Content-Length',0)))
            self.send_response(204)
            self.end_headers()
        else:self.send_error(404)
    def log_message(self,*args):pass
    def copyfile(self,*args):
        try:super().copyfile(*args)
        except (ConnectionAbortedError,ConnectionResetError,BrokenPipeError):pass
server=ThreadingHTTPServer(('127.0.0.1',0),partial(Handler,directory=str(site)))
Thread(target=server.serve_forever,daemon=True).start()
url='http://127.0.0.1:'+str(server.server_port)+'/'
with sync_playwright() as pw:
    b=pw.chromium.launch(channel='msedge',args=['--disable-features=msDownloadsHub,DownloadBubble'])
    p=b.new_page(reduced_motion='reduce',accept_downloads=True)
    p.set_default_timeout(6000)
    errors=[]
    p.on('pageerror',lambda e:errors.append(str(e)))
    p.on('response',lambda r:errors.append(r.url) if r.status>=400 else None)
    for w,h in [(320,740),(360,800),(390,844),(620,900),(768,900),(820,1080),(1024,768),(1440,1000)]:
        p.set_viewport_size(dict(width=w,height=h))
        p.goto(url)
        assert p.evaluate('document.documentElement.scrollWidth<=innerWidth'),w
        assert p.evaluate('document.querySelector("#results").clientHeight > 250'),w
        if w in (390,1440):p.screenshot(path=str(root/f'preview-{w}.png'))
        if w not in (390,1440):continue
        p.fill('#searchbar input','不存在的资料')
        p.click('form button')
        p.click('[data-reset]')
        p.fill('#searchbar input','幼鱼')
        p.press('#searchbar input','Enter')
        assert p.locator('.result').count()==2
        p.click('.result[data-doc="3"]')
        if w==390:
            assert '16.4' in p.inner_text('dialog')
            p.click('#dismiss')
        else:
            assert '16.4' in p.inner_text('#preview')
            p.click('[data-zoom]')
            p.keyboard.press('Escape')
        p.fill('#searchbar input','平均体长')
        p.click('[data-ai]')
        assert '18.6' in p.inner_text('.answer')
        p.click('#pet')
        p.click('[data-pet="cat"]')
        assert 'cat.svg' in p.get_attribute('#pet img','src')
        p.click('[data-page="1"]')
        assert '16.4' in p.inner_text('.compare')
        p.click('[data-jump="2"]')
        p.click('[data-copy]')
        assert '复制' in p.inner_text('[data-copy]')
        p.click('[data-page="3"]')
        p.click('.translate')
        assert p.locator('dialog img').evaluate('e=>e.complete && e.naturalWidth>1000')
        p.keyboard.press('Escape')
        p.click('a[href="#privacy"]')
        assert p.locator('#privacy').evaluate('e=>e.open')
        if w==390:
            p.click('.hamburger')
            p.click('nav a[href="#guide"]')
        p.click('.ctas [data-movie]')
        p.wait_for_function("document.querySelector('video').currentTime>.4")
        assert p.locator('video').evaluate('v=>v.duration>128')
        p.click('#dismiss')
        assert not p.locator('video').count()
        if w==1440:
            assert len(set(p.locator('a.big.primary').evaluate_all('els=>els.map(e=>e.href)')))==1
            with p.expect_download(timeout=12000) as download:p.click('.ctas a')
            with download.value.path().open('rb') as f:assert hash_file(f)==expected
            print('Installer delivered and verified:',download.value.suggested_filename)
        print(w,'OK')
    assert not errors,errors
    p.context.close()
    b.close()
server.shutdown()
print('Layout, player, mobile menu, previews, product demo, ZIP contents and installer hash passed.')
