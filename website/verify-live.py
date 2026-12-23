"""Read the public site without a local HTTP proxy. No server credentials needed."""
import hashlib
import sys
import time
import urllib.request
import urllib.error
from html.parser import HTMLParser
from urllib.parse import urljoin
from pathlib import Path

base = 'https://yangzz.online/SourceLoom/'
installer = base+'assets/SourceLoom_0.13.0_x64-setup.exe'
size = 186423571
expected = '52d9565d5c0acd446bb766bfc2485629a081da80103db9f7a16d34588627d80c'
client = urllib.request.build_opener(urllib.request.ProxyHandler({}))

class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.downloads = []
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'a' and 'download' in a:
            self.downloads.append(urljoin(base, a['href']))

def get(url, method='GET', headers=None):
    req = urllib.request.Request(url, headers=headers or {}, method=method)
    response = client.open(req, timeout=24)
    if response.url != url:
        response.close()
        raise RuntimeError('Unexpected redirect '+response.url)
    return response

def check():
    with client.open(base.rstrip('/'), timeout=20) as r:
        assert r.url == base, r.url
        links = Links()
        links.feed(r.read().decode('utf8'))
        assert links.downloads == [installer]*2, links.downloads
        print('Page and both download buttons OK', r.url, flush=True)
    local = Path(__file__).resolve().parent/'public'
    for path in [local/'site.css',local/'site.js',*(local/'assets').glob('*')]:
        if not path.is_file() or path.name.startswith('.'):
            continue
        with get(urljoin(base,path.relative_to(local).as_posix()),'HEAD') as r:
            assert int(r.headers['Content-Length']) == path.stat().st_size, path.name
    with get(installer,headers={'Range':'bytes=0-31'}) as r:
        print('Installer response', r.status, r.headers.get('Content-Type'), r.headers.get('Content-Range'), flush=True)
        assert r.read(2) == b'MZ'
    with get('https://yangzz.online/','HEAD') as r:
        print('Main site', r.status, r.headers.get('ETag'),flush=True)
    sha = hashlib.sha256()
    received=0
    with get(installer) as r:
        while chunk:=r.read(1024*1024):
            sha.update(chunk)
            received+=len(chunk)
            if received%(32*1024*1024)==0:print('Downloaded MiB', received//1048576,flush=True)
    assert received == size and sha.hexdigest()==expected,(received,sha.hexdigest())
    print('Verified',installer,received,sha.hexdigest(), flush=True)

if __name__=='__main__':
    deadline=time.monotonic()+(int(sys.argv[1]) if len(sys.argv)>1 else 0)
    while True:
        try:
            with get(base,'HEAD') as response:
                if response.status==200:break
        except urllib.error.URLError as error:
            if time.monotonic()>=deadline:raise
            print(time.strftime('%H:%M:%S'),str(error),flush=True)
        time.sleep(15)
    check()
