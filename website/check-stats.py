"""PHP 8.2 integration check. Isolated temporary data, example nginx logs and loopback only."""
import os, sys, socket, subprocess, tempfile, shutil, time, sqlite3, csv, io, hashlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from playwright.sync_api import sync_playwright

base=Path(__file__).resolve().parent
php=Path(sys.argv[1]).resolve() if len(sys.argv)>1 else base.parent/'.tmp/web-release/php82-test/php.exe'
args=[str(php),'-n','-d','extension_dir='+str(php.parent/'ext'),'-d','extension=pdo_sqlite'] if os.name=='nt' else [str(php)]
with tempfile.TemporaryDirectory() as tmp:
    folder=Path(tmp)
    private=folder/'private'
    public=folder/'public'
    site=public/'SourceLoom'
    shutil.copytree(base/'public',site,ignore=shutil.ignore_patterns('*.exe'))
    exe='SourceLoom_0.7.0_x64-setup.exe'
    (site/'assets'/exe).write_bytes(b'MZ small test fixture')
    env=dict(os.environ,SL_DATA_DIR=str(private))
    def cli(*action, stdin=None):
        return subprocess.check_output([*args,str(site/'admin/cli.php'),*action],env=env,stdin=stdin).decode('utf8').strip()
    password=cli('init').splitlines()[-1]
    assert len(password)==32 and '已初始化' in cli('init')
    db=sqlite3.connect(private/'metrics.sqlite',isolation_level=None)
    def one(sql):return db.execute(sql).fetchone()
    ts=datetime.now(timezone(timedelta(hours=8)))
    log=folder/'access.log'
    def record(path,status=200,size=241379824,method='GET'):
        stamp=ts.strftime('%d/%b/%Y:%H:%M:%S +0800')
        return f'127.0.0.1 - - [{stamp}] "{method} {path} HTTP/2.0" {status} {size} "-" "test"\n'
    download='/SourceLoom/assets/'+exe
    log.write_bytes((''.join([record('/SourceLoom/?utm_source=xhs'),record('/'),
        record(download),record(download,206,30),record(download,206,60),record(download,200,234),
        record(download,404,24),record(download,method='HEAD'),record(download,304,0)])+record(download)[:18]).encode())
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        address='127.0.0.1:'+str(sock.getsockname()[1])
    url='http://'+address+'/SourceLoom/'
    logfile=folder/'server.log'
    with logfile.open('wb') as stderr:
        server=subprocess.Popen([*args,'-d','session.save_path='+str(private),'-S',address,'-t',public],stderr=stderr,env=env)
        try:
            with sync_playwright() as pw:
                b=pw.chromium.launch(channel='msedge',args=['--disable-features=msDownloadsHub,DownloadBubble'])
                page=b.new_page(viewport={'width':1360,'height':940},reduced_motion='reduce')
                page.set_default_timeout(6000)
                errors=[]
                page.on('pageerror',lambda e:errors.append(str(e)))
                admin=url+'admin/index.php'
                page.goto(admin+'?csv=1')
                assert page.locator('#pass').count() and '官网概览' not in page.inner_text('body')
                page.fill('#pass',password)
                page.click('button.primary')
                assert page.locator('.summary strong').all_inner_texts()==['0','0','0','—','—'],page.inner_text('body')[:250]
                print('Private login, empty-state rendering OK',flush=True)
                for _ in range(2):cli('import',str(log))
                assert one('SELECT fulls,ranges,incomplete,bytes FROM transfers')==(1,2,1,241380148)
                with log.open('ab') as f:f.write(record(download)[18:].encode())
                cli('import',str(log))
                assert one('SELECT fulls,ranges,incomplete FROM transfers')==(2,2,1)
                assert one('SELECT n FROM page_logs')==(1,)
                rotated=folder/'new.log'
                rotated.write_bytes(record(download).encode())
                with rotated.open('rb') as f:cli('import','-',stdin=f)
                with rotated.open('rb') as f:cli('import','-',stdin=f)
                assert one('SELECT fulls FROM transfers')==(3,),one('SELECT fulls FROM transfers')
                print('Logs: GET, HEAD, 206, interruption, incomplete line, incremental import OK',flush=True)
                def click_event(action):
                    with page.expect_response(lambda r:r.url.endswith('event.php')) as pending:
                        action()
                    response=pending.value
                    assert response.status==204,(response.status,response.text()[:100])
                    assert set(response.request.post_data_json)=={'event','id','source'}
                click_event(lambda:page.goto(url+'?utm_source=xhs'))
                click_event(lambda:page.reload())
                assert one("SELECT COUNT(DISTINCT visitor),SUM(n) FROM hits WHERE event='pv' AND source='xhs'")== (1,2)
                click_event(lambda:page.click('[data-page="1"]'))
                click_event(lambda:page.click('[data-page="2"]'))
                click_event(lambda:page.click('.ctas [data-movie]'))
                page.click('#dismiss')
                for _ in range(2):
                    with page.expect_download() as dl:
                        click_event(lambda:page.click('.ctas a[download]'))
                    assert dl.value.path().read_bytes()==b'MZ small test fixture'
                page.click('#site-stats summary')
                page.click('#stats-choice')
                page.reload()
                assert page.locator('#stats-choice').text_content()=='开启访问统计',page.locator('#stats-choice').text_content()
                assert one("SELECT SUM(n) FROM hits WHERE event='pv'")== (2,)
                page.goto(admin)
                summary=page.locator('.summary strong').all_inner_texts()
                assert summary[:4]==['2','1','2','100.0%'],summary
                assert '小红书' in page.inner_text('body') and '宣传片播放' in page.inner_text('body')
                with page.expect_download() as dl:page.click('.tools .primary')
                export=list(csv.reader(io.StringIO(dl.value.path().read_text('utf-8-sig'))))
                assert len(export)==8 and export[1][1:6]==['2','1','2','1','1'],export[:2]
                print('Real browser events, UV, source, downloads, conversion, video, opt-out, CSV OK',flush=True)
                db.execute('DELETE FROM hits')
                db.execute('DELETE FROM transfers')
                db.execute('DELETE FROM page_logs')
                for i in range(30):
                    day=(ts-timedelta(days=i)).date().isoformat()
                    count=[73,102,143,96,65,78,42][i%7]
                    db.executemany('INSERT INTO hits VALUES(?,?,?,?,?,?)',[(day,str(j),'pv',['xhs','xhs','github','wechat','direct'][j%5],'0.7.0',1+(j%4==1)) for j in range(count)])
                    db.executemany('INSERT INTO hits VALUES(?,?,?,?,?,?)',[(day,str(j),'download','xhs','0.7.0',1) for j in range(count//4)])
                    db.executemany('INSERT INTO hits VALUES(?,?,?,?,?,?)',[(day,'0',event,'xhs','0.7.0',count//(j+2)) for j,event in enumerate(['play','preview','search','compare','ai','translate'])])
                    db.execute('INSERT INTO transfers VALUES(?,?,?,?,?,?)',(day,'0.7.0',count//6,2,1,241379824*(count//6)+400))
                    db.execute('INSERT INTO page_logs VALUES(?,?)',(day,count*2))
                page.reload()
                page.locator('.nav span').evaluate("(e)=>e.textContent='站点统计 · 模拟数据预览'")
                page.screenshot(path=str(base/'stats-preview.png'))
                page.click('a[href="?days=30"]')
                page.wait_for_selector('main > article:last-child tbody tr:nth-child(30)')
                assert page.locator('main > article:last-child tbody tr').count()==30
                page.set_viewport_size({'width':390,'height':850})
                assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
                page.locator('.nav span').evaluate("(e)=>{e.style.display='block';e.textContent='模拟数据'}")
                page.screenshot(path=str(base/'stats-mobile.png'))
                page.click('button[name=logout]')
                assert page.locator('#pass').count()
                page.fill('#pass',password)
                page.click('button.primary')
                assert page.locator('.summary').count()
                cli('reset')
                page.reload()
                assert page.locator('#pass').count()
                assert not errors,errors
                page.context.close()
                b.close()
                print('30-day view, mobile, logout and reset OK')
        except Exception:
            print(logfile.read_text('utf8',errors='replace')[-1250:])
            raise
        finally:
            server.terminate()
            server.wait()
            db.close()
